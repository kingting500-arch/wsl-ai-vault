# WSLg 浏览器启动与隔离故障排查

## 1. 首次启动无窗口（`path_service.cc Failed to get the path for 1001`）

- **常见原因**：沙箱普通用户 `dev` 的 `/home/dev/.config` 或 `/home/dev/.cache` 属主误设为 `root`（权限 `755`），导致 Chrome 无法创建独立用户配置目录。
- **处理方式**：将上述目录属主恢复为 `dev:dev`（权限 `700`），可运行 `scripts/fix_browser_profile.py` 自动检查并修复，无需关闭 Chrome 自身沙箱。

## 2. WebRTC 本地地址防泄露策略

- Chrome 受管策略文件（`/etc/opt/chrome/policies/managed/`）应使用标准字段名 **`WebRtcIPHandling`**（而非旧写法 `WebRtcIPHandlingPolicy`），设为 `disable_non_proxied_udp`。
- 可通过 `scripts/fix_chrome_policy.py` 与 `scripts/verify_webrtc.py` 验证隔离配置下 ICE 候选数量为 `0`。

## 3. 中文字体与 Emoji 显示方框

- 默认精简 Linux 镜像可能缺少中文字体，可运行 `scripts/install_cjk_fonts.py` 安装标准 `fonts-noto-cjk` 与 `fonts-noto-color-emoji`，同时保持系统 `en_US.UTF-8` 区域与配置时区不变。

## 4. WSLg 桌面客户端窗口假死或单例锁冲突

- 当 Windows 宿主机长时间休眠或网络切换后，WSLg 底层 `msrdc.exe` 连接可能断开，导致 Linux 客户端退化为无窗口的后台残留进程并占住 `SingletonLock`。
- `scripts/launch_sandbox_browser.py` 已内置两重自愈逻辑：检测并重启无窗口的挂死 `msrdc.exe`，以及在重新拉起前干净终止无可见窗口的残留单例进程并等待锁文件释放。
