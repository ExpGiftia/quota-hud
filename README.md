# Quota HUD

[English](README.en.md)

Windows 桌面上的小型额度悬浮窗，提供 Python／PySide6 和 C／Win32 两个独立版本。

- 显示 DeepSeek 余额、当日变化和余额比例。余额比上次成功刷新时上涨，圆环会把新余额设为 100%。重启后重新计算。
- 显示 ChatGPT／Codex 的 5 小时和每周用量及重置时间。也支持 OpenAI 组织月度费用和本机 Codex token 用量。
- 支持拖动、双击收成贴边竖条、系统托盘、全局热键和全屏自动隐藏。默认热键为 Ctrl+Alt+Q。

## 运行

适用于 Windows 10 或 11 x64。

| 版本 | 从源码运行 |
| --- | --- |
| Python | 安装 Python 3.12，双击 [启动（调试）.bat](启动（调试）.bat) 创建环境。之后可双击 [启动.vbs](启动.vbs)。 |
| C | 安装 Visual Studio 的「使用 C++ 的桌面开发」工作负载。从 [native-c](native-c/) 运行 build.cmd，再打开生成的 out/QuotaHUD.exe。 |

本地发布目录为 `dist`。解压对应版本后打开 EXE。C 版可单独运行 EXE，Python 版请保留包括 `_internal` 在内的整个文件夹。

在项目虚拟环境中生成 Python 打包版。

```powershell
.\.venv\Scripts\python.exe -m pip install PyInstaller
.\.venv\Scripts\python.exe -m PyInstaller --onedir --windowed --name QuotaHUD-Python app\main.py
```

## 设置与数据

从 HUD 或托盘右键菜单打开「设置」。DeepSeek 需要 API Key。Codex 凭据可留空，程序会尝试读取本机 Codex 登录。Codex 用量接口可能随客户端变化。OpenAI 组织费用需要 Admin Key，两版都支持手动配置。

配置、额度缓存和余额记录写入程序目录下的 data。API 凭据用于向对应服务请求数据。可在退出程序后删除 data 目录里的文件来重置本地配置和记录。

## 本地验证

- Python 版可运行 tools/selftest.py 检查布局和余额圆环，运行 tools/contrast.py 检查深浅配色。使用项目的 .venv\Scripts\python.exe 执行即可。
- C 版构建后，可运行 out\quota-test.exe 验证接口解析，再运行 out\QuotaHUD.exe --smoke-test 检查窗口和菜单。详细步骤见 [C 版开发说明](native-c/README.md)。

## 许可证

项目源码采用 [MIT 许可证](LICENSE)。打包附带的第三方组件适用各自的许可证。
