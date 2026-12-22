using System.IO;
using System.Threading.Tasks;
using UnityEditor;
using UnityEngine;

namespace XxTools.BlenderBackend.Editor
{
    public sealed class BlenderBackendWindow : EditorWindow
    {
        private string backendRoot = System.Environment.GetEnvironmentVariable("BLENDER_BACKEND_ROOT") ?? "";
        private string blenderExe = System.Environment.GetEnvironmentVariable("BLENDER_EXE") ?? "";
        private int selectedTaskIndex;
        private Vector2 scroll;
        private string paramsJson = "{\n  \"input_model\": \"\"\n}";
        private string status = "就绪";

        private static readonly string[] TaskIds =
        {
            "model_check_reset",
            "texture_auto_mapping"
        };

        private static readonly string[] TaskNames =
        {
            "模型检查重置",
            "贴图一键映射"
        };

        public static void Open()
        {
            GetWindow<BlenderBackendWindow>("Blender 后台处理");
        }

        private void OnGUI()
        {
            scroll = EditorGUILayout.BeginScrollView(scroll);
            EditorGUILayout.LabelField("Blender 后台处理底座", EditorStyles.boldLabel);
            backendRoot = EditorGUILayout.TextField("底座目录", backendRoot);
            blenderExe = EditorGUILayout.TextField("Blender", blenderExe);
            selectedTaskIndex = EditorGUILayout.Popup("任务", selectedTaskIndex, TaskNames);

            EditorGUILayout.Space(6);
            using (new EditorGUILayout.HorizontalScope())
            {
                if (GUILayout.Button("载入示例参数", GUILayout.Height(26)))
                    LoadSampleParams();
                if (GUILayout.Button("打开输出目录", GUILayout.Height(26)))
                    EditorUtility.RevealInFinder(Path.Combine(backendRoot, "outputs"));
            }

            EditorGUILayout.LabelField("任务 JSON", EditorStyles.boldLabel);
            paramsJson = EditorGUILayout.TextArea(paramsJson, GUILayout.MinHeight(180));

            if (GUILayout.Button("运行任务", GUILayout.Height(32)))
                _ = RunSelectedTaskAsync();

            EditorGUILayout.Space(8);
            EditorGUILayout.LabelField("状态", EditorStyles.boldLabel);
            EditorGUILayout.TextArea(status, GUILayout.MinHeight(140));
            EditorGUILayout.EndScrollView();
        }

        private void LoadSampleParams()
        {
            var fileName = TaskIds[selectedTaskIndex] + ".sample.json";
            var path = Path.Combine(backendRoot, "examples", fileName);
            if (!File.Exists(path))
            {
                status = "示例参数不存在：" + path;
                return;
            }
            paramsJson = File.ReadAllText(path);
            status = "已载入：" + path;
        }

        private async Task RunSelectedTaskAsync()
        {
            try
            {
                status = "正在运行：" + TaskNames[selectedTaskIndex];
                Repaint();
                var result = await BlenderBackendClient.RunTaskAsync(backendRoot, TaskIds[selectedTaskIndex], paramsJson, blenderExe);
                status = "ExitCode: " + result.ExitCode + "\nResult: " + result.ResultJsonPath + "\n\n" + result.Stdout + result.Stderr;
            }
            catch (System.Exception ex)
            {
                status = ex.ToString();
            }
            Repaint();
        }
    }
}
