# Windows 本机交付

在维护者这台已安装科研通的 Windows 电脑上更新桌面软件时，交付包括更新本机安装和验证桌面「科研通」快捷方式。在临时库完成回归并用 `desktop/_build/build_installer.ps1` 生成安装包后，运行 `desktop/_build/update_local_install.ps1`。它沿用注册的安装目录，正常关闭旧窗口，执行升级，再从桌面快捷方式打开软件并核对窗口、进程和版本。功能测试使用独立库与模型配置。
