# Moto QR Archive · 一车一码带锁机车保养档案 & 免注册修车笔记

一套专为摩托车店与个人骑手设计的**轻量级保养档案系统**，包含**两个开箱即用的版本**：

1. **GitHub 主力版（`app.py` · 一车一码带密码锁档案）**
   - **贴码建档**：给客户车上贴一个固定二维码（含 8 位防猜解校验码）。
   - **扫码只读**：客户自己或外店修车师傅扫码直接看到车辆特点、注意事项、下次保养日期/里程、历次更换部件标签、现场照片及**修改时间留痕**（核对在外店动过哪些部件）。
   - **密码解锁管理**：仅持有密码的店主/授权技师可在网页解锁，支持登记新记录、编辑车辆特点、修改/删除异常记录或一键清空档案；**绝不在 URL 中明文暴露密码**。
   - **高画质轻压缩**：上传照片自动按 EXIF 纠正方向，超过 2048px 等比缩放并以 JPEG 88% 质量保存。

2. **零服务器免注册简易版（`docs/index.html` · 扫码即用笔记本）**
   - 纯前端单文件，无需购买服务器、无需注册任何账号。
   - 顾客或同行扫你的 GitHub Pages 二维码打开后，点击 **「复制为我的本地笔记」**，即可将数据保存在自己手机浏览器本地（IndexedDB）中随时增删改查、压缩传图、导出 JSON 备份，也支持填入自己的 GitHub Token 同步到个人仓库。

---

## 快速上线方式

### 方式一：零服务器免费静态部署（推荐简易版）
1. 点击本仓库右上角 **Fork**，将项目复制到你的 GitHub 账号下。
2. **GitHub Pages（最简单）**：进入你的仓库 `Settings -> Pages -> Build and deployment`，Source 选择 `Deploy from a branch`，Branch 选择 `main` + `/docs`，保存后等待 1 分钟即可获得专属网址 `https://<你的用户名>.github.io/moto-qr-archive/`。
3. **Cloudflare Pages（国内手机 4G 访问更快）**：登录 Cloudflare Dashboard -> `Workers & Pages -> Create -> Pages -> Connect to Git`，选择你 Fork 的仓库，**Build output directory** 填 `docs`，点击部署即可永久免费使用。

### 方式二：在自己的 Linux 服务器部署带密码锁版（`app.py`）
```bash
git clone https://github.com/DongAier/moto-qr-archive.git
cd moto-qr-archive
cp .env.example .env
# 编辑 .env，务必修改 EDIT_PASSWORD、URL_SALT 和 APP_SECRET
nano .env
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```
启动后访问 `http://你的服务器IP:5000/admin` 即可登录管理总台并生成“一车一码”二维码贴纸。
