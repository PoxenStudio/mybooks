# MyBooks：个人数字图书馆

[![GitHub License](https://img.shields.io/github/license/poxenstudio/mybooks)](https://github.com/poxenstudio/mybooks/blob/master/LICENSE)
[![Docker Pulls(MyBooks)](https://img.shields.io/docker/pulls/poxenstudio/mybooks.svg)](https://hub.docker.com/r/poxenstudio/mybooks)
![GitHub stars](https://img.shields.io/github/stars/PoxenStudio/mybooks.svg?logo=github)
![GitHub commit activity](https://img.shields.io/github/commit-activity/w/PoxenStudio/mybooks?logo=github)

<p align="center">
  <img src="document/mybooks.png" alt="logo" />
</p>

私有化部署的个人书库，在完善书籍管理的基础上，集成AI藏书助手，不断拓展多人分享和共读的功能。内置Calibre服务, 完全兼容Calibre数据。([English](document/README.en.md))

![Example](document/example.jpg)

* 内置 AI 助手：书库问答、元数据补全、找书推荐
* 浏览器打开即用，电脑、手机和 WAP 简版都有适配，带暗黑模式
* 兼容 Calibre 书库，已有书籍、元数据和封面直接可用；也可以交给 [MyReader](https://github.com/PoxenStudio/MyReader)、KoReader、静读天下（OPDS）来读

## 视频演示

https://github.com/user-attachments/assets/70d50bce-e184-463b-b159-8ecd95c7359c

高清视频在 B 站：[MyBooks-强大自由的个人电子书库](https://www.bilibili.com/video/BV1AdUFz1EKN)。

## 快速开始

### 桌面版安装包（Windows / macOS / Linux）

到 [Releases](https://github.com/PoxenStudio/mybooks/releases) 下载对应安装包，双击安装即可，不需要 Docker、WSL2，也不用另外装 calibre（自带 calibre 7.6 和 FFmpeg）。

* Windows：`MyBooks-Desktop-Setup-*.exe`
* macOS：`MyBooks-Desktop-*-macos-*.dmg`，未做公证，首次打开请在 Finder 里右键「打开」
* Linux：`.deb` 或 `.AppImage`

卸载或升级都不会删除书库和数据，各平台的数据目录见[开发者指南](document/Development.zh_CN.md#桌面版安装包)。

### Docker

所有支持 Docker 的平台都可以使用，包括你的NAS设备和服务器等。

新建一个 `docker-compose.yml` ，或在NAS上使用Docker管理工具新增项目并指定Compose内容 ：

```yaml
services:
  mybooks:
    image: poxenstudio/mybooks
    restart: always
    ports:
      - "3000:80"
    volumes:
      - ./mybooks-data:/data
    environment:
      - PUID=1000
      - PGID=1000
      - TZ=Asia/Shanghai
```

在同目录执行：

```bash
docker compose up -d
```
NAS上在创建完项目后，进行构建即可。

浏览器打开 <http://localhost:3000>，按初始化向导创建管理员账号即可使用。

`PUID` / `PGID` 换成你的用户 ID，`TZ` 改成所在时区。`./mybooks-data` 里放着书库、数据库、日志和配置，迁移时整份带走。要加 HTTPS 端口或换挂载目录，参考仓库里的 [docker-compose.yml](docker-compose.yml)。

不想用 compose 的话，一条命令也行：

```bash
docker run -d --name mybooks -p 8080:80 -v "$PWD/mybooks-data:/data" poxenstudio/mybooks
```

### 放进第一批书

登录后有三种方式：

* 点页面右下角的上传按钮，把电子书拖进去
* 已有 Calibre 书库：在 `volumes` 里把原来的 `library` 目录挂到容器的 `/data/books/library`，启动后直接读到
* 书多的话，在设置里打开「监控导入目录」，把文件放进容器的 `/data/books/imports` 就会自动入库

### 手动安装 / 从源码运行

参考[开发者指南](document/Development.zh_CN.md)。

## 主要功能

**书库管理**

* 批量扫描导入，支持监控导入目录自动入库、同名书籍自动替换
* 电子书格式互转（epub / azw3 / pdf），Word 文档和 TXT 小说也能入库
* 元数据批量编辑，中文搜索简繁体同时命中
* 实体书入库、自定义分类、自定义图标与用户头像

**阅读与分享**

* 多账号、权限分组，书籍可设为私藏（仅上传者可见）
* 书单、书评、书籍推荐与读书卡片，方便成员之间分享和共读
* 共享笔记，书单可开放给访客只读，单本书也能生成带提取码、有效期和次数限制的分享链接
* 阅读数据统计、浏览记录、阅读状态管理

**对外连接**

* WebDAV（`/books`）连接，可与支持同步的阅读器和客户端互通
* OPDS（阅读类 App 通用协议），可配合静读天下、KyBooks 等使用
* 推送书籍到 Kindle 和支持 Wi-Fi 传书的设备
* Podcast 服务，把书库变成播客源
* MCP 服务（`/api/mcp/stream`），让外部 AI 工具直接操作书库

Windows 下连接 WebDAV、MCP 客户端怎么配，见[开发者指南](document/Development.zh_CN.md#外部连接与客户端配置)。

**扩展**

* EPUB 转有声书，内置多个中英文声音
* 工具箱：PDF 压缩、格式转换、自定义工具脚本
* AI 助手：书库问答、元数据补全、自动分类与智能推荐

## MyBooks 生态

* **[MyReader](https://github.com/PoxenStudio/MyReader)**：与 MyBooks 深度绑定的电子书阅读器，用于阅读 MyBooks 书库中的书籍
* **[MyNexus](https://github.com/PoxenStudio/MyNexus)**：你的阅读搭子，将电子书转为你的个人知识库
* **[MyBooks Extension](https://github.com/PoxenStudio/extensions)**：MyBooks 浏览器扩展，用于方便地查询和上传电子书
* **[MyNovel2EPUB](https://github.com/PoxenStudio/MyNovel2EPUB)**：把本地或 MyBooks 书库里的文本小说转换为 EPUB
* **[PDF 处理工具](https://github.com/PoxenStudio/pdftools)**：PDF 转 EPUB 等 PDF 处理工具
* **[Skills](https://github.com/PoxenStudio/skills)**：电子书管理技能集合
* **[KoReader 插件](https://github.com/PoxenStudio/mybooks-koreader-plugin)**：与 KoReader 集成，同步阅读进度和标注
* **[MyDict](https://github.com/PoxenStudio/mydict)**：MyBooks 词典服务，可在 MyReader 中使用和自定义词典
  * **[MyDict 应用](https://github.com/toyqiu/mydict-desktop) @ toyqiu**：MyDict 的浏览器扩展，页面查词
  * **[MyDict Extension](https://github.com/toyqiu/mydict-extension) @ toyqiu**：MyDict 的浏览器扩展，页面查词
* **[Tools Builder](https://github.com/PoxenStudio/tools_builder)**：MyBooks 工具构建器，用于构建自定义工具
* **[MyMoments](https://github.com/PoxenStudio/MyMoments)**：家庭记事服务
* **[MyBrowser](https://github.com/PoxenStudio/MyBrowser)**：基于 Chromium 定制的 MyBrowser 浏览器

AI 工具里的书库操作见 [MyBooks Skill](https://clawhub.ai/poxenstudio/mybooks)（旧版为 [Talebook Skill](https://clawhub.ai/poxenstudio/talebook)），自定义工具开发见 [开发 MyBooks 工具](https://mybookstop.github.io/docs/manual/tool-development)。

## 文档

* [使用指南](document/UserGuide.zh_CN.md)：功能说明与常见问题
* [开发者指南](document/Development.zh_CN.md)：手动安装、源码开发、桌面版构建
* [Web API 文档](document/WebAPI.md)
* [功能手册](https://mybooks.top/talebook/features.html)
* [项目首页](https://mybooks.top)


## 贡献者

[![MyBooks contributors](document/images/contributors.svg)](https://github.com/PoxenStudio/mybooks/graphs/contributors?from=2025-06-01)

## 致谢

我们自 2025 年 6 月开始基于 [talebook v25.06.26](https://github.com/talebook/talebook) 开发，感谢 Rex 等几位朋友贡献的优秀项目和前后端框架。感谢 Calibre 项目提供了强大的电子书管理核心功能。

本项目仍然坚持开源免费，遵循项目的开源协议，期望能持续成为书友们的好帮手。

## 声明

* 仅面向个人和家庭的私有书库，不做公开站点搭建
* 本项目没有维护任何公开的书库站点
* 中国境内个人不允许在线出版，维护公开书籍网站属于违法违规行为，请仅作个人使用
* 代码以 BSD-2-Clause 协议开源，随包分发的第三方组件遵循各自许可

## 联系我们

<div align="center">
  <img src="document/qq_group.jpg" alt="QQ 群" />
  &nbsp;&nbsp;&nbsp;&nbsp;
  <img src="document/gongzhonghao_mybooks.jpg" alt="MyBooks" />
</div>

---

<div align="center">
  邮箱: 📧 <a href="mailto:poxenstudio@gmail.com">poxenstudio@gmail.com</a>
  &nbsp;·&nbsp;
  项目首页: <a href="https://mybooks.top">https://mybooks.top</a>
</div>
