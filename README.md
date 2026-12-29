# WSL AI Vault

Windows 11 + WSL2 独立隔离工作台与本机 GPU / 多模态 API 协同桥梁。

将浏览器、桌面客户端与终端开发环境隔离在独立的加固版 WSL2 Linux 实例中，通过**双层默认拒绝防火墙 + 旁路由固定出口 + 10 项启动前门禁**约束网络边界，同时经由宿主机的**最小权限脱敏网关（`:18100`）**将本机 GPU（ComfyUI、MiniMax H3、Blender OptiX/CUDA）与外部多模态 API（Gemini / OpenAI / Tripo）安全桥接进沙箱。

---

## 系统架构

```mermaid
flowchart LR
    subgraph Host["Windows 11 宿主机"]
        UI["WPF 桌面控制台<br/>launcher/ClaudeSandbox.cs"]
        GW["脱敏算力与 API 网关 :18100<br/>arizona_sandbox/gateway.py"]
        Comfy["ComfyUI / MiniMax H3 :8188<br/>(按需启动 + 空闲释放显存)"]
        Blender["Blender OptiX"]
        Keys["宿主机密钥库<br/>config/*.secret.local.json"]
        HVFW["Hyper-V WSL 防火墙<br/>默认出站拒绝"]
        UI --> GW
        GW --> Comfy
        GW --> Blender
        GW --> Keys
    end

    subgraph WSL["WSL2 独立沙箱 (claude-az)"]
        Apps["Claude Desktop / Claude Code<br/>WSLg Chrome (D3D12 WebGL)<br/>Linux Blender CUDA"]
        MCP["stdio MCP Bridge<br/>local-gpu-bridge"]
        Gate["10 项启动门禁<br/>sandbox/preflight.py"]
        TUN["sing-box TUN (tun0)<br/>+ nftables 默认拒绝"]
        Apps --> MCP
        Apps --> Gate
        Apps --> TUN
    end

    subgraph Router["独立旁路由 (Linux)"]
        Egress["dedicated SOCKS5 :17898<br/>nftables 源 IP 白名单"]
        WD["自愈看门狗<br/>sandbox-watchdog.timer"]
        WD --> Egress
    end

    MCP -- "HTTP :18100 (仅宿主机网关IP + Token)" --> GW
    TUN -- "仅 tunnel UID 允许访问旁路由 :17898" --> Egress
    HVFW -. "仅放行旁路由 :17898 与宿主机 :18100" .-> WSL
    Egress --> Internet["固定住宅出口 IP"]
```

---

## 核心特性

### 1. 纵深网络与环境隔离
- **双层默认拒绝防火墙**：
  - 沙箱内部：`nftables`（`sandbox/render_network.py`）默认拒绝所有入站、转发与 IPv6；出站仅允许 `lo`、`tun0`、宿主机网关 `:18100`，以及限定 `tunnel` 系统用户访问旁路由指定 SOCKS5 端口。
  - 宿主机侧：Windows Hyper-V WSL 防火墙（`scripts/Enable-WSLNetworkGuard.ps1` / `Sync-WSLNetworkGuard.ps1`）默认出站阻断，仅精确放行旁路由端口与宿主机 `:18100` 入站。
- **10 项启动前门禁（`sandbox/preflight.py`）**：启动任何客户端或浏览器前强制校验唯一固定出口 IP、目标时区与区域、无 Windows 业务盘挂载、禁用 Windows `.exe` 互操作、无代理环境变量残留、IPv6 关闭、TUN 活跃及防火墙就绪；任一项失败立即中止启动。
- **旁路由自愈看门狗（`router/sandbox-watchdog.py`）**：定时探测专用出口，连续失败才刷新同一条中继链路并带冷却保护；一旦检测到出口 IP 漂移立即熔断隔离，防止回退直连。
- **WSLg 硬件加速与 WebRTC 防护**：原生启用 Mesa D3D12 硬件 WebGL 1/2，配合受管策略关闭 WebRTC 本地地址泄露（详见 [docs/chrome-gpu-acceleration.md](docs/chrome-gpu-acceleration.md)）。

### 2. 本机 GPU 算力桥接（`local-gpu-bridge` MCP）
沙箱内通过 stdio MCP 接入宿主机 GPU，所有输入/输出严格限制在 `io/inbox` 与 `io/outbox` 交换边界内（带路径越界与符号链接拦截、SQLite 串行队列、产物 SHA-256 校验）：

| MCP 工具 | 用途 |
| --- | --- |
| `gpu_host_health` | 检查宿主机网关、ComfyUI 状态及交换目录 |
| `gpu_template_catalog` | 查询已注册工作流模板与参数边界 |
| `gpu_job_status` | 轮询异步 GPU 任务状态与产物哈希 |
| `minimax_local_run` | 运行本地 ComfyUI 的 MiniMax H3 视频/音频驱动工作流 |
| `comfyui_run_workflow` | 运行已注册的 ComfyUI 固定模板 |
| `comfyui_workflow_catalog` | 查询动态图白名单（核心节点、本地模型与参数上限） |
| `comfyui_run_dynamic` | 提交受校验的自由组合 ComfyUI 图（限制节点数/分辨率/步数/防环） |
| `blender_run_optix` | 执行已注册的宿主机 Blender OptiX 渲染模板 |

此外，ComfyUI 采用**按需拉起 + 空闲自动请求卸载显存**策略，日常对话与浏览不占用显存。详情见 [docs/creative-tools.md](docs/creative-tools.md)。

### 3. 零泄漏多模型 API 反向代理（Key 永不进沙箱）
宿主机 `:18100` 网关内置三组隔离反向代理，沙箱内仅持有本地随机生成的代理令牌，真实供应商 API Key 始终留在宿主机：
- **Gemini Proxy（`arizona_sandbox/gemini_proxy.py`）**：支持**多密钥池自动故障转移**（配额 429/鉴权失败自动按优先级切换），支持 Interactions API、Files/Batch 上传，严格拦截敏感响应头与错误文本中的密钥/项目号/邮箱回显。
- **OpenAI Proxy（`arizona_sandbox/openai_proxy.py`）**：按最小权限策略仅开放图像生成/编辑端点（`/images/*`），屏蔽账号管理、组织信息与无关模型调用，并脱敏上游报错中的 `org-*`、`proj_*` 与邮箱。
- **Tripo 3D Proxy（`arizona_sandbox/tripo_proxy.py`）**：开放 3D 生成、文件上传、贴图/网格后处理与任务查询端点，屏蔽历史账单与密钥管理接口。

### 4. 原生 WPF 桌面控制台（`launcher/ClaudeSandbox.cs`）
- 零第三方构建链，直接使用 Windows 内置 .NET Framework `csc.exe` 编译（`scripts/Build-SandboxLauncher.ps1`）。
- 提供顶部四维实时状态栏（出口门禁、沙箱内存与一键休眠、本机显卡显存/温度监控、算力网关状态与一键释放显存）、客户端/浏览器/Windows Terminal 启动器、拖放素材自动英文脱敏投递台以及系统托盘驻留。详见 [docs/desktop-launcher.md](docs/desktop-launcher.md)。

---

## 目录结构

```text
wsl-ai-vault/
├── arizona_sandbox/      # 宿主机 FastAPI 网关、MCP 桥接、ComfyUI/Blender 适配器、多模型 API 代理、安全校验
├── config/               # 工作流模板、节点白名单、network.json 及全部 *.example.json 配置模板
├── docs/                 # 桌面控制台、GPU 创作工具、Chrome 图形加速与故障排查文档
├── launcher/             # Windows WPF 桌面管理面板源码 (C#)、图标、Manifest 与字体
├── router/               # 旁路由 systemd 单元、nftables 入站白名单、自愈看门狗
├── sandbox/              # WSL2 配置、nftables/sing-box 渲染器、10 项启动门禁、WebGL 检测页、工作区说明
├── scripts/              # Windows PowerShell 防火墙/启动/编译脚本与 Python 运维脚本
└── tests/                # 网关边界、动态图安全、多模型代理脱敏、看门狗策略单元测试
```

---

## 快速开始

### 1. 准备本地配置（所有私密文件均被 `.gitignore` 忽略）
1. 创建 Python 3.12+ 虚拟环境并安装依赖：
   ```powershell
   python -m venv .host-venv
   .\.host-venv\Scripts\pip.exe install -r requirements.lock
   ```
2. 编辑 `config/network.json`，填入你自己的固定出口 IP、时区、旁路由局域网 IP 和专用 SOCKS5 端口（模板默认使用 RFC 5737 示例地址 `203.0.113.10` 与 `192.0.2.10`）。
3. 复制 `config/*.example.json` 为对应的 `*.local.json` 并填入本机路径与 API Key（绝不要提交到版本库）：
   - `config/host.wsl.local.json` / `config/bridge.wsl.local.json`
   - `config/landing.local.json` / `config/router-auth.local.json`
   - `config/gemini.secret.local.json` / `config/openai.secret.local.json` / `config/tripo.secret.local.json`（按需启用）
4. 生成高熵本地令牌文件（`config/bridge.token` 及各 `*-proxy.token`）。

### 2. 部署旁路由与 WSL2 防火墙
- **旁路由端**：按 `router/sandbox-router-firewall` 替换你的 LAN 网卡名与宿主机 LAN IP，通过 `scripts/stage_router.py` 与 `scripts/activate_router.py` 部署独立出口服务及 `sandbox-watchdog.timer`（通过环境变量 `SANDBOX_ROUTER_HOST`、`SANDBOX_ROUTER_USER`、`SANDBOX_ROUTER_SSH_DIR` 指定 SSH 参数）。
- **宿主机端**：管理员 PowerShell 运行 `scripts/Enable-WSLNetworkGuard.ps1` 开启 Hyper-V WSL 默认出站拒绝与最小放行规则；后续通过 `scripts/Start-ArizonaSandbox.ps1` 按需启动：
  ```powershell
  # 仅检查门禁并拉起本机网关
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Start-ArizonaSandbox.ps1 -Mode Check

  # 启动独立沙箱浏览器 / 桌面客户端 / 终端 CLI
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Start-ArizonaSandbox.ps1 -Mode Browser
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Start-ArizonaSandbox.ps1 -Mode Desktop
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Start-ArizonaSandbox.ps1 -Mode Claude
  ```
- **编译桌面控制台（可选）**：
  ```powershell
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Build-SandboxLauncher.ps1 -InstallShortcuts
  ```

---

## 运行单元测试

所有单元测试均不依赖真实外网或真实密钥，可直接在宿主机 Python 环境运行：

```powershell
.\.host-venv\Scripts\python.exe -m unittest discover -s tests -v
```

在 WSL 沙箱内部可单独运行启动门禁回归测试：

```bash
python3 sandbox/test_preflight.py
```

---

## 安全与使用边界

- WSL2 共享 Windows 内核并包含必要的 WSLg/驱动系统挂载，属于轻量级隔离工作台而非物理独立主机，不提供对任意服务端风控规则的绝对保证。
- 宿主机 `.local.json`、`*.token`、`runtime/`、`validation/` 与 WSL 虚拟磁盘（`*.vhdx`）包含个人凭据和运行态数据，切勿上传公开仓库。
- 如需完整撤回 Windows 侧 WSL 防火墙规则，可管理员运行 `scripts/Rollback-WSLNetworkGuard.ps1`（自动恢复首次启用前导出的策略快照）。

## License

[MIT](LICENSE)
