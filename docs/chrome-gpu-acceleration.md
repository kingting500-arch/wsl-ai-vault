# WSLg Chrome 图形加速与 WebGL 配置说明

## 问题背景

在默认 WSL2 Ubuntu 环境中，Mesa 可能优先选择软件渲染后端（`llvmpipe`），导致 `glxinfo -B` 显示 `Accelerated: no`，Chrome 的 WebGL 1/2 与 OpenGL 被列入硬件黑名单。

## 解决方案

1. 在沙箱中安装标准 Mesa 图形运行库：`mesa-utils`、`libegl-mesa0`、`libgl1-mesa-dri`、`libglx-mesa0`、`libgles2`（已集成在 `sandbox/bootstrap.sh`）。
2. 在启动浏览器的进程环境中显式指定 WSLg D3D12 后端与目标独显适配器（已集成在 `sandbox/preflight.py`）：
   - `GALLIUM_DRIVER=d3d12`
   - `MESA_D3D12_DEFAULT_ADAPTER_NAME=NVIDIA`（如使用 AMD/Intel 独显可对应调整）

上述配置仅选择系统真实提供的 WSLg D3D12 图形通道，不添加 `--ignore-gpu-blocklist`、`--no-sandbox` 或 `--disable-gpu-sandbox` 等降低浏览器安全性的参数。

## 本地验证

项目内置独立的 WebGL 1/2 检测页（`sandbox/webgl-check.html` 与 `sandbox/webgl-check-server.py`），通过 `failIfMajorPerformanceCaveat: true` 验证真实硬件上下文、着色器编译、离屏绘制与像素回读：

```powershell
# 在宿主机准备检测页
.\.host-venv\Scripts\python.exe scripts\prepare_webgl_check.py
```

随后在沙箱内运行检测服务或直接在隔离 Chrome 中打开 `chrome://gpu`，确认 Canvas、Compositing、Rasterization 与 WebGL 均为 `Hardware accelerated`。

参考资料：
- [WSLg Architecture](https://github.com/microsoft/wslg/blob/main/README.md)
- [GPU selection in WSLg](https://github.com/microsoft/wslg/wiki/GPU-selection-in-WSLg)
