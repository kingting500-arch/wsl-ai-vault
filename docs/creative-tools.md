# 沙箱创作工具指南（Blender / ComfyUI / MiniMax H3）

## 1. 沙箱内 Blender CUDA 渲染

沙箱内可直接安装 Linux 版 Blender 4.5（默认路径 `/opt/blender-4.5.14-linux-x64`，软链为 `blender`），支持在无头脚本中直接调用本机 NVIDIA CUDA GPU：

```bash
blender --background --factory-startup --python-exit-code 1 --python /home/dev/workspace/your_scene.py
```

在 `bpy` 脚本中启用 CUDA 设备：

```python
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type = 'CUDA'
prefs.get_devices()
for device in prefs.devices:
    device.use = device.type == 'CUDA'
bpy.context.scene.render.engine = 'CYCLES'
bpy.context.scene.cycles.device = 'GPU'
```

宿主机同时也提供 `blender_run_optix` MCP 模板入口，适用于需要宿主机原生 OptiX 管线的渲染任务。

## 2. 受限动态 ComfyUI 工作流

沙箱通过 `local-gpu-bridge` MCP 接入宿主机 ComfyUI：

1. 先调用 `comfyui_workflow_catalog` 获取当前允许的 21 类核心节点、已安装模型清单与参数上限（仅查目录不会拉起 ComfyUI）。
2. 再调用 `comfyui_run_dynamic` 提交经过校验的工作流图：

```json
{
  "workflow": {
    "1": {"class_type": "EmptyImage", "inputs": {"width": 512, "height": 512, "batch_size": 1, "color": 2113664}},
    "2": {"class_type": "ImageInvert", "inputs": {"image": ["1", 0]}},
    "3": {"class_type": "SaveImage", "inputs": {"images": ["2", 0]}}
  },
  "wait_timeout": 120
}
```

安全约束（由 `arizona_sandbox/dynamic_workflow.py` 强制执行）：
- 上限：最多 40 个节点、3 个采样节点、2 个保存节点、最大边长 1536、最大 batch 2、最大采样步数 50。
- 拒绝未知节点、环路、错误端口类型以及绕过数值边界的标量连接；限制 LoRA / ControlNet / conditioning 展开次数以防内存膨胀。
- `LoadImage.image` 仅接受 `io/inbox/` 下的单帧 PNG/JPEG/WebP 相对路径（最大 32 MiB、边长 1536），网关重新编码为 PNG 后转入 ComfyUI；`SaveImage` 禁止传入 `filename_prefix`，输出路径由网关分配。

当宿主机 ComfyUI 升级更新节点定义时，在宿主机审查后运行 `python -m scripts.prepare_dynamic_nodes` 刷新 `config/dynamic-nodes.json`。

## 3. MiniMax H3 本地视频工作流

MiniMax H3 自定义节点通过 `minimax_local_run` 与已审查模板（`config/templates/minimax_h3_*.json`）运行，涵盖：
- `minimax_h3_t2v` / `minimax_h3_i2v`：文生视频 / 图生视频。
- `minimax_h3_audio_drive`：参考图 + 外部音频驱动对口型视频。
- `minimax_h3_image_t2i` / `minimax_h3_image_edit` / `minimax_h3_image_edit_2ref`：图像生成与参考图编辑。

所有生成任务均进入宿主机 SQLite 串行队列，通过 `gpu_job_status` 查询进度与产物 SHA-256；队列空闲时网关自动请求 ComfyUI 卸载模型以释放显存。
