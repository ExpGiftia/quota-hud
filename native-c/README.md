# Quota HUD C 版

独立的 Windows 桌面版，使用 C17、Win32 和 WinHTTP。HUD 的 DirectWrite 渲染由 C++ 适配层调用。仓库根目录仍是 Python／PySide6 版。

## 构建和运行

需要安装带有「使用 C++ 的桌面开发」工作负载的 Visual Studio，以及 Windows SDK。这个工作负载提供 MSVC 的 C 编译器。

```powershell
.\build.cmd
.\out\quota-test.exe
.\out\QuotaHUD.exe
```

从项目根目录运行 `powershell -ExecutionPolicy Bypass -File .\native-c\package.ps1`，可在 `dist` 生成 `QuotaHUD-C.zip` 和解压版目录。程序静态链接 MSVC 运行库，解压到可写目录后即可在 Windows 10／11 x64 上运行。ZIP 中包含 EXE、许可证和说明，首次运行时会创建本地数据目录。

程序优先使用系统安装的思源黑体 CN。C 版在可执行文件旁的 `out/data` 保存设置、余额基线和最近快照。两版的配置文件各自独立，可以在 C 版的设置窗口重新填写密钥。Codex 凭据留空时，从 `CODEX_HOME` 或用户目录下的 `.codex` 读取登录状态。

## 操作

| 操作 | 效果 |
| --- | --- |
| 拖动展开的 HUD | 移动并记住位置 |
| 双击 HUD | 收起为屏幕右侧竖条 |
| 单击竖条 | 展开到原来的位置 |
| `Ctrl+Alt+Q` 或单击托盘图标 | 切换显示与隐藏 |
| 右键 HUD 或托盘图标 | 刷新、置顶、跟随壁纸取色、设置和退出 |

HUD 显示 DeepSeek 余额和今日变化、Codex 5 小时与每周用量，以及额度重置时间。可在悬浮提示查看每周重置时间和积分。未连接 Codex 时，可显示配置了 Admin Key 的 OpenAI 本月花费，或本地 Codex token 用量。设置还支持定时刷新、全屏自动隐藏和开机自启。网络请求使用 Windows 自动代理设置。

DeepSeek 圆环以每次启动后首次获取的正余额为 100%。只要余额比上一次成功刷新时上涨，就以新余额为 100%，即使它低于此前的峰值。重新启动或改用另一组 DeepSeek 凭据时自动重置。获取基准前圆环显示「—」。

C 版使用半透明渐变 HUD。右键、托盘菜单和设置窗口使用同一套圆角界面，跟随 Windows 的应用浅色或深色模式。HUD 的壁纸取色可以独立设置。
同时运行两个版本时，可为 C 版设置不同的全局热键。

## 本地验证

`quota-test.exe` 使用固定 JSON 样例验证三个数据源的解析。`QuotaHUD.exe --smoke-test` 检查窗口初始化、展开与收起尺寸以及设置入口。测试使用模拟响应和现有系统环境，无需联网请求额度接口。
