# Twitter Bot V2

一个把 X（Twitter）推文同步到 Telegram 的机器人项目，包含：

- Telegram 机器人
- Flask 管理后台
- 本地 SQLite 数据库
- 多用户名并发同步
- 失败推文重试

## 功能概览

- 全量同步 / 继续同步
- 支持同步多个 X 用户
- 同步时按用户名显示进度
- 视频下载后上传到 Telegram
- 同步结束时自动清理本次下载的临时媒体文件
- 推文发送失败自动重试 3 次
- 全量同步结束后可一键重试失败推文
- 管理后台可查看和修改用户、套餐、群组等数据

## 项目结构

```text
twitter-bot-v2/
├─ bot/               Telegram 机器人入口与处理器
├─ admin/             Flask 管理后台
├─ config/            配置文件
├─ database/          数据库代码模块
├─ data/              实际数据库文件目录
├─ sync/              X 获取与 Telegram 发送逻辑
├─ videos/            同步过程中产生的临时媒体文件
├─ run.py             一键启动 Bot + 后台
├─ requirements.txt   Python 依赖
└─ docker-compose.yml Docker 部署文件
```

## 运行环境

- Windows / Linux 均可
- Python 3.9+
- 可访问 Telegram 和 X

## 快速开始

### 1. 安装依赖

```powershell
pip install -r requirements.txt
```

### 2. 配置项目

当前代码默认从 `config/settings.py` 读取主要配置。

重点确认：

- `config/settings.py` 中的 `BOT_TOKEN`
- `config/settings.py` 中的 `ADMIN_PORT`
- 如需修改后台账号密码，可用环境变量：
  - `ADMIN_USERNAME`
  - `ADMIN_PASSWORD`

运行前必须先填写 Telegram Bot Token，否则机器人无法启动。

请先打开 `config/settings.py`，把下面这行改成你自己的 Token：

```python
# Telegram Bot Token
BOT_TOKEN = '这里填token'
```

只有先填写这里的 `BOT_TOKEN`，`python run.py` 或 `python bot/main.py` 才能正常运行。

当前代码里的数据库位置固定为：

```text
data/bot.db
```

### 3. 启动项目

#### 一键启动 Bot + 管理后台

```powershell
python run.py
```

#### 只启动 Bot

```powershell
python bot/main.py
```

#### 只启动管理后台

```powershell
python admin/app.py
```

## 管理后台

默认地址：

```text
http://127.0.0.1:5000/login
```

默认账号密码：

```text
admin / admin123
```

说明：

- 如果数据库中已经保存过后台账号密码，则优先使用数据库里的配置
- 否则使用 `config/settings.py` / 环境变量中的配置

## Telegram 机器人使用流程

### 1. 启动机器人

先运行：

```powershell
python run.py
```

然后在 Telegram 中打开机器人，发送：

```text
/start
```

### 2. 添加群组

把机器人拉进目标群组或频道后，获取群组 ID。

项目里内置了：

```text
/getid
```

### 3. 配置 Cookies

在机器人菜单中设置 X 的 Cookies，用于抓取推文。

### 4. 添加要同步的用户名

在机器人菜单中添加 X 用户名。

### 5. 开始同步

支持：

- 全量同步
- 继续同步
- 多用户名并发同步

## 同步说明

### 并发

当前代码中，多个用户名同步时默认最多并发 3 个用户。

位置：

- `bot/handlers/sync.py`

### 失败重试

- 单条推文发送失败会自动重试 3 次
- 3 次都失败后会记录到数据库
- 全量同步结束后会出现“重试失败推文”按钮

### 进度显示

当前同步进度按用户名展示，包含：

- 状态
- 当前页数
- 发送
- 下载
- 成功
- 失败

### 临时文件清理

同步过程中会在 `videos/` 下生成临时媒体文件。

现在的行为：

- 单条推文发送完成后，会删除这条对应的临时文件
- 点击“结束同步”后，会清理这次同步下载的临时文件
- 下次同步会重新下载所需媒体

## 数据库说明

### 实际使用的数据库

项目真正使用的是：

```text
data/bot.db
```

### 删除数据库后会怎样

如果你删除了 `data/bot.db`：

- 下次启动项目时会自动重新创建数据库
- 表结构会自动初始化
- 但原有用户、群组、Cookies、同步记录等数据都会丢失

建议删除前先备份。

### `database/` 目录是什么

`database/` 是数据库代码模块目录，不是实际存数据的目录。

真正的数据文件仍然在：

```text
data/bot.db
```

## Docker

### 启动

```powershell
docker-compose up -d --build
```

### 当前 compose 行为

- 挂载 `./data:/app/data`
- 挂载 `./videos:/app/videos`
- 暴露后台端口 `5000`

注意：

当前代码中的 `BOT_TOKEN` 默认直接写在 `config/settings.py`，不是标准环境变量读取模式。  
如果你要做纯环境变量部署，建议你自己再把 `BOT_TOKEN` 改成从环境变量读取。

## 常用文件

- `run.py`：一键启动入口
- `bot/main.py`：机器人主入口
- `admin/app.py`：后台主入口
- `config/settings.py`：项目配置
- `data/bot.db`：数据库文件
- `sync/twitter_api.py`：X 抓取与 Telegram 发送逻辑
- `bot/handlers/sync.py`：同步流程与进度显示

## 备注

- 当前仓库里如果存在 `database/bot.db` 之类的空文件，可以忽略，它不是正式数据库
- 推荐定期备份 `data/bot.db`
- 建议不要把真实的 Token、Cookies、账号密码提交到公开仓库
