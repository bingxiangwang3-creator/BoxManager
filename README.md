# 元件盒子 Linux/NAS 版

这是“元件盒子”的 Linux/NAS 版本，通过 NAS 上的 `/dev/usb/lp0` 直接驱动 GB20 标签打印机，不依赖 Windows 蓝牙或 Windows 打印驱动。

- 部署说明：`README-NAS.md`
- Windows 蓝牙版在仓库的 `main` 分支。
- 本分支数据库为空白模板，首次启动会从 `db.seed.sqlite3` 复制；不包含业务数据。
- 管理员账号保留，密码需要手动输入。
