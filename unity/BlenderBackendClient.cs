using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using UnityEngine;
using Debug = UnityEngine.Debug;

namespace XxTools.BlenderBackend
{
    public static class BlenderBackendClient
    {
        public static string ResolveBackendRoot(string fallbackRoot = "")
        {
            var configured = Environment.GetEnvironmentVariable("BLENDER_BACKEND_ROOT");
            return string.IsNullOrWhiteSpace(configured) ? fallbackRoot : configured;
        }

        public sealed class Result
        {
            public int ExitCode;
            public string Stdout;
            public string Stderr;
            public string ResultJsonPath;
        }

        public static Task<Result> RunTaskAsync(string backendRoot, string taskId, string paramsJson, string blenderExe = "", string jobId = "")
        {
            if (string.IsNullOrWhiteSpace(backendRoot))
                throw new ArgumentException("backendRoot is required");
            if (string.IsNullOrWhiteSpace(taskId))
                throw new ArgumentException("taskId is required");

            var tempDir = Path.Combine(backendRoot, "outputs", "_unity_temp");
            Directory.CreateDirectory(tempDir);
            var paramsPath = Path.Combine(tempDir, taskId + "_" + DateTime.Now.ToString("yyyyMMdd_HHmmss") + ".json");
            File.WriteAllText(paramsPath, paramsJson, new UTF8Encoding(false));
            return RunTaskFileAsync(backendRoot, taskId, paramsPath, blenderExe, jobId);
        }

        public static async Task<Result> RunTaskFileAsync(string backendRoot, string taskId, string paramsPath, string blenderExe = "", string jobId = "")
        {
            var script = Path.Combine(backendRoot, "scripts", "run_task.ps1");
            if (!File.Exists(script))
                throw new FileNotFoundException("Blender backend runner not found", script);

            var arguments = new StringBuilder();
            arguments.Append("-NoProfile -ExecutionPolicy Bypass -File ");
            arguments.Append(Quote(script));
            arguments.Append(" -Task ").Append(Quote(taskId));
            arguments.Append(" -Params ").Append(Quote(paramsPath));
            if (!string.IsNullOrWhiteSpace(blenderExe))
                arguments.Append(" -Blender ").Append(Quote(blenderExe));
            if (!string.IsNullOrWhiteSpace(jobId))
                arguments.Append(" -JobId ").Append(Quote(jobId));

            var startInfo = new ProcessStartInfo
            {
                FileName = "powershell.exe",
                Arguments = arguments.ToString(),
                WorkingDirectory = backendRoot,
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };

            using (var process = Process.Start(startInfo))
            {
                if (process == null)
                    throw new InvalidOperationException("Failed to start Blender backend process");

                var stdoutTask = process.StandardOutput.ReadToEndAsync();
                var stderrTask = process.StandardError.ReadToEndAsync();
                await Task.Run(() => process.WaitForExit());
                var stdout = await stdoutTask;
                var stderr = await stderrTask;
                var resultPath = FindResultPath(stdout);
                if (!string.IsNullOrWhiteSpace(stdout))
                    Debug.Log(stdout);
                if (!string.IsNullOrWhiteSpace(stderr))
                    Debug.LogWarning(stderr);
                return new Result
                {
                    ExitCode = process.ExitCode,
                    Stdout = stdout,
                    Stderr = stderr,
                    ResultJsonPath = resultPath
                };
            }
        }

        public static void EnsureOutputFile(Result result, string outputPath)
        {
            if (result == null)
                throw new ArgumentNullException(nameof(result));
            if (result.ExitCode != 0)
                throw new InvalidOperationException("Blender backend task failed. Result: " + result.ResultJsonPath + "\n" + result.Stdout + result.Stderr);
            if (string.IsNullOrWhiteSpace(outputPath))
                throw new ArgumentException("outputPath is required");
            if (!File.Exists(outputPath))
                throw new FileNotFoundException("Blender backend finished but output file was not created", outputPath);
        }

        private static string Quote(string value)
        {
            return "\"" + value.Replace("\"", "\\\"") + "\"";
        }

        private static string FindResultPath(string stdout)
        {
            const string marker = "\"result_file\":";
            foreach (var line in stdout.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries))
            {
                var index = line.IndexOf(marker, StringComparison.Ordinal);
                if (index < 0)
                    continue;
                var valueStart = line.IndexOf('"', index + marker.Length);
                if (valueStart < 0)
                    continue;
                var valueEnd = line.IndexOf('"', valueStart + 1);
                if (valueEnd < 0)
                    continue;
                return line.Substring(valueStart + 1, valueEnd - valueStart - 1).Replace("\\\\", "\\");
            }
            return "";
        }
    }
}
