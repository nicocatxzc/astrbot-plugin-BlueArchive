# astrbot-plugin-BlueArchive

## 简介

一个适用于Astrbot的《蔚蓝档案》攻略插件，可以查询角色攻略，卡池和活动排期。  
所有触发指令均可手动配置

## 使用方法

- 发送`/攻略 学生`查找有关特定学生的相关攻略图，数据来自本地 `data/` 数据包
- 发送`/攻略 30-1` 或 `/攻略 H30-1` 查询主线关卡攻略图（`X-X` / `HX-X`），数据来自本地 `data/stage/`
- 找不到角色或关卡攻略数据时会提示「无相关攻略数据，请联系管理员下载数据包」
- 发送`/国服千里眼`/`/国际服千里眼`查询相关服务器的卡池排期
- 发送`/国服活动`/`/国际服活动`查询相关服务器的活动排期
- 发送`/刷新缓存`清空 Arona 与排期缓存；也可发送`/刷新缓存 攻略`或`/刷新缓存 排期`（关卡直接读取本地数据，不使用缓存）

## 图片与缓存

- 本地角色评价图和关卡攻略图保持爬取时的原格式直接发送；通过 Arona 接口获取的图片（如排期回退）默认转换为 WebP（默认质量 80、最大宽度 1600px）。
- Arona 攻略缓存有效期一周：按接口返回的 `hash` 缓存在 `cache/arona/`，同时记住名称对应的缓存文件，一周内直接命中缓存。
- 关卡攻略直接读取 `data/stage_index.json` 指向的 `data/stage/<关卡名>.<ext>`；同一关卡有多张图时后续图片命名为 `<关卡名>_2.<ext>`、`<关卡名>_3.<ext>`。
- 排期缓存有效期一小时：活动排期图按同一时间戳成对缓存，过期后重新获取；网络请求失败会重试，刷新失败时使用已有的过期缓存。
- 刷新缓存命令会删除 Arona/排期缓存文件，下次查询时重新获取；关卡数据不会因为刷新缓存被删除。

## 模块

- `main.py`：插件入口、指令路由和消息转换
- `guide/`：Arona 攻略查询和一周攻略缓存
- `characters/`：角色与攻略数据更新爬虫，以及角色名反查、本地角色/关卡攻略图片路径查询工具库
- `stage/`：关卡名解析和本地 `data/stage_index.json` 查询
- `schedule/`：GameKee 排期获取、重试和一小时排期缓存
- `gamekee/`：GameKee 公共请求客户端与 content 节点解析，供排期使用
- `common/`：图片转换、配置读取、返回结构和缓存写入工具

## 本地数据与爬虫

- 相关资料来源于 GameKee 和 Kivo wiki。`data/` 是本地数据包，不在仓库中；使用角色/关卡攻略前先运行爬虫或下载完整数据包解压到插件根目录。
- `uv run characters/update_characters.py`：更新 `data/characters.json`。
- `uv run characters/update_guides.py`：更新角色评价图片（`data/<学院>/<角色>.<ext>`）及 `data/guide_index.json`。
- `uv run characters/update_stage.py`：更新主线关卡图片（`data/stage/<关卡名>.<ext>`）及 `data/stage_index.json`。
- 爬虫每次请求前随机等待 0.2–0.5 秒；进度分别保存在 `data/.cache/gamekee-guides/state.json` 和 `data/.cache/gamekee-stage/state.json`。章节最后更新时间（`updated_at`）、版本号与 content 指纹未变时，断点恢复会跳过整章/篇已获取内容。
- 图片的原始文件名记录在 `data/image_index.json`；角色评价爬虫和关卡爬虫共用这份索引，原图文件名相同的图片只下载一次，多个索引条目指向同一个相对路径。
- `characters.resolve_character_name()` / `characters.get_guide_image_path()` / `characters.get_stage_image_paths()` 提供本地查询；无数据时统一提示「无相关攻略数据，请联系管理员下载数据包」。
