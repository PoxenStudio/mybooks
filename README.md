# MyBooks: Personal Calibre WebServer
[![GitHub License](https://img.shields.io/github/license/poxenstudio/mybooks)](https://github.com/poxenstudio/mybooks/blob/master/LICENSE)
[![Docker Pulls(MyBooks)](https://img.shields.io/docker/pulls/poxenstudio/mybooks.svg)](https://hub.docker.com/r/poxenstudio/mybooks)
![GitHub stars](https://img.shields.io/github/stars/PoxenStudio/mybooks.svg?logo=github)
![GitHub commit activity](https://img.shields.io/github/commit-activity/w/PoxenStudio/mybooks?logo=github)

<p align="center">
  <img src="document/mybooks.png" alt="logo" />
</p>

An enhanced personal books management webserver built on Calibre + Vue, beautiful and easy-to-use. ([English](document/README.en.md))

## 简单好用的个人图书管理系统
本项目专注于个人及家庭私有电子书、实体书管理，以及多账号的阅读管理，不适用于站点搭建。后续目标是结合AI提供更多的扩展阅读内容，形成个人的知识库。
![Example](document/example.jpg)

本系统与电子书阅读器不同，主要功能在于对电子书的管理功能。阅读器可以灵活选择，欢迎使用与MyBooks深度绑定的[MyReader](https://github.com/PoxenStudio/myreader)。

### Windows 桌面版

仓库自带 [`desktop/`](desktop/README.md)：Tauri 2 + WebView2 + PyInstaller 后端，不依赖 WSL2、Docker 或单独安装 calibre。桌面安装包版本与 MyBooks 的 `v*` tag 对齐，构建时从 MyReader 最新版本拉取静态阅读器；构建和数据布局见 [desktop/README.md](desktop/README.md)。

**友情提醒：中国境内网站，个人是不允许进行在线出版的，维护公开的书籍网站是违法违规的行为！建议仅作为个人使用！**

### 项目介绍
MyBooks特性包括:
* 支持阅读数据统计与展示
* 支持用户书单创建与分享
* 通过工具箱提供丰富的书籍管理工具
* 支持WAP简版页面，供精简浏览器访问
* 支持监听导入目录并自动导入新书
* 支持提供Podcast服务，让书库变播客
* 支持以WebDAV连接及数据同步
* 支持推送到支持Wifi传书的设备及Kindle上
* 支持自定义分类
* 支持添加实体书
* 支持阅读管理
* 集成epub2audio将epub转换有声书，内置多个中文及英文声音。
* 更新Calibre 7.6，系统使用Ubuntu 24.04
* 支持中文搜索时，使用简繁体同时搜索
* 支持epub、azw3、pdf互转, 支持Word文档入库
* 支持将图书指定为私藏模式，仅有上传者可见
* UI风格美化 - 增加暗黑模式
* 支持切换不同图标，支持设置用户头像
* 阅读器支持颜色样式切换，字体切换(提供4个内置字体)

扩展工具：
* 在Chromium系列浏览器，包括Chrome和Edge中安装扩展，可以快速方便进行查询和电子书上传，详情见[MyBooks Browser Extension](https://github.com/poxenstudio/extensions)。
* 在AI工具，如OpenClaw、QClaw中集成[MyBooks Skill](https://clawhub.ai/poxenstudio/mybooks)[之前为Talebook Skill]。
* KoReader插件：[mybooks-koreader-plugin](https://github.com/PoxenStudio/mybooks-koreader-plugin)


目前提供的能力如下：
![architecture](document/architecture.png)

### MyBooks 生态

- **[MyReader](https://github.com/PoxenStudio/MyReader)**：与 MyBooks 深度绑定的电子书阅读器，用于阅读 MyBooks 书库中的书籍。
- **[MyNexus](https://github.com/PoxenStudio/MyNexus)**：你的阅读搭子, 将电子书转为你的个人知识库。
- **[MyBooks Extension](https://github.com/PoxenStudio/extensions)**：MyBooks 浏览器扩展, 用于在方便地进行查询和电子书上传。
- **[MyNovel2EPUB](https://github.com/PoxenStudio/MyNovel2EPUB)**：专注于将本地或者电子书库MyBooks上的文本小说。
- **[PDF处理工具](https://github.com/PoxenStudio/pdftools)**：PDF 转 EPUB 转换等PDF处理工具。
- **[Skills](https://github.com/PoxenStudio/skills)**: 电子书管理技能集合。
- **[Koreader plugin](https://github.com/PoxenStudio/mybooks-koreader-plugin)**：MyBooks KoReader 插件, 用于与 Koreader 集成。
- **[MyDict](https://github.com/PoxenStudio/mydict)**：MyBooks 词典服务, 用于在 MyReader 中使用字典, 可以自定义词典。
  - **[MyDict 应用](https://github.com/toyqiu/mydict-desktop) @ toyqiu**：MyDict的浏览器扩展，页面查词。
  - **[MyDict Extension](https://github.com/toyqiu/mydict-extension) @ toyqiu**：MyDict的浏览器扩展，页面查词。
- **[Tools Builder](https://github.com/PoxenStudio/tools_builder)**：MyBooks 工具构建器, 用于构建自定义的 MyBooks 工具。
- **[MyMoments](https://github.com/PoxenStudio/MyMoments)**：家庭记事服务。
- **[MyBrowser](https://github.com/PoxenStudio/MyBrowser)**：基于Chromium定制的MyBrowser 浏览器


## 贡献者
[![MyBooks contributors](document/images/contributors.svg)](https://github.com/PoxenStudio/mybooks/graphs/contributors?from=2025-06-01)

### 致谢
我们自2025年6月开始基于[talebook v25.06.26](https://github.com/talebook/talebook)开发，感谢Rex等几位朋友贡献的优秀项目和前后端框架，也要感谢Calibre项目提供了强大的电子书管理的核心功能。本项目仍然会坚持开源免费, 遵循项目的开源协议，期望能持续成为书友们的好帮手。


### Web API
[Web API文档](document/WebAPI.md)

### 关注项目
公众号```Talebook```

![Talebook](document/gongzhonghao_talebook.jpg)


## Docker

部署比较简单，建议采用docker，镜像地址：[dockerhub](https://hub.docker.com/r/poxenstudio/mybooks)
* 已经调整基于```Ubuntu 24.04```和```Calibre 7.6```构建, 改善兼容性。Docker运行的UID/GID不要设置为```root```(ID:0)。

推荐使用`docker-compose`，下载仓库中的配置文件[docker-compose.yml](docker-compose.yml)，然后执行命令启动即可。
若希望修改挂载的目录或端口，请修改docker-compose.yml文件。

```
wget https://raw.githubusercontent.com/PoxenStudio/mybooks/master/docker-compose.yml
docker-compose -f docker-compose.yml  up -d
```

如果使用原生docker，那么执行命令：
`docker run -d --name mybooks -p <本机端口>:80 -v <本机data目录>:/data poxenstudio/mybooks`


例如
`docker run -d --name mybooks -p 8080:80 -v /tmp/demo:/data poxenstudio/mybooks`

## Windows安装

> **系统要求：Windows 10 2004（build 19041）及以上，或 Windows 11，并支持启用 WSL2（需在 BIOS 中开启 CPU 虚拟化）。**
>
> - Windows 10 LTSC 2019（1809 / build 17763）等仅支持 WSL1 的系统**无法运行**本安装包：安装程序需要导入 WSL2 实例，WSL1 不支持。
> - 安装前可在 PowerShell 用 `wsl -l -v` 确认（能正常执行即可，已有发行版的 `VERSION` 列应为 2）；仅支持 WSL1 的旧系统会提示「命令行选项无效」。
> - 未启用 WSL 时，Windows 10 2004+ / Windows 11 可执行 `wsl --install` 后重启。

自 v3.47 起提供独立的 Windows 安装程序，不依赖 Docker。可以在各个 release 的附件中下载。
![Wins Installer](document/win_installer.png)

安装后可以会出现```MyBooks Service```程序, 提供停止、重启和卸载操作。
启动后，服务通过本机ip可以访问。
![windows_service](document/win_service.png)

数据目录在当前用户的AppData/Local目录下， 可以直接查看。

## 使用WebDAV连接
WebDAV URL地址: `http://<ip or domain>:<port>/books`
* macOS下
在`连接到服务器`输入对应的URL进行连接:
![WebDAV_macOS](document/webdav_macOS.png)

* Windows下
如果未配置https, 需要先将WebClient修改为支持HTTP协议：
```
1. 打开注册表, (运行->输入regedit)
2. 找到 HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Services\WebClient\Parameters, 将BasicAuthLevel改为2
3. 以超级管理员身份运行PowerShell, 先入输入net stop webclient 和 net start webclient.
```
然后通过`映射网络驱动器`连接到指定URL：
![WebDav_Windows](document/webdav_Windows.png)
访问列表:
![WebDAV_Windows_Explorer](document/webdav_Window_2.png)

## 使用MCP Service
从v3.15.0开始，支持MCP服务，可以集成到AI工具中使用。现在使用流程会提示提供账号信息进行登录，然后才能正常使用。
```
{
  "mcpServers": {
    "talebook": {
      "type": "streamableHttp",
      "url": "http://<ip>:<port>/api/mcp/stream",
      "description": "Local ebooks management system"
    }
  }
}
```

## 使用Skill操作书库
详情见[MyBooks Skill](https://clawhub.ai/poxenstudio/mybooks)。
旧的[Talebook Skill](https://clawhub.ai/poxenstudio/talebook)。

## 自定义工具扩展书库功能
详情见[开发 MyBooks 工具](https://mybookstop.github.io/docs/manual/tool-development)。

## 常见问题

常见问题请参阅[使用指南](document/UserGuide.zh_CN.md)，无法解决的话，提个ISSUE, 或进入公众号私信。

手动安装请参考[开发者指南](document/Development.zh_CN.md)

**再次声明！本项目没有维护任何公开的书库站点。**


## 项目首页
[PoxenStudio MyBooks](https://mybooks.top)

## 联系邮箱
📧 [poxenstudio@gmail.com](mailto:poxenstudio@gmail.com)
