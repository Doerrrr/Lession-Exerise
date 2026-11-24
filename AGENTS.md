# AGENTS.md · 听写本维护说明

这个文件给后续接手本项目的 AI / 开发者看。

## 判卷入口

- 使用应用内的「AI 判卷」。应用在发送请求前处理空白、完全匹配的参考义项，以及当前账号此前被模型判对的相同答案。
- 其余题目调用 DeepSeek 或兼容的 `/chat/completions` 接口。AI 返回不完整时提示重试。
- 答题纸和答题包用于备份。不要手工改写 `data/checks/`，也不要另设本地判卷 CLI。

## 项目结构

- `server.py` — 本地 HTTP 服务，默认 `127.0.0.1:8765`
- `dictation/` — 词库、种子抽样、答题纸、进度派生、AI 判卷
- `tools/build_words.py` — 从 ECDICT 构建 `data/words.json`
- `web/` — 原生 HTML/CSS/JS 前端
- `data/` — 全部用户数据；`data/checks/` 是学习进度的唯一事实来源
- `tests/` — `python -m unittest discover -s tests -v`

## 启动 / 检查服务

```bat
python server.py --open
```

或双击 `start.bat`。默认地址 `http://127.0.0.1:8765`；端口被占用时会顺延，以服务窗口打印的地址为准。

```powershell
Invoke-RestMethod http://127.0.0.1:8765/api/health
```

不要把服务改成监听 `0.0.0.0`，这是本机单用户工具。

## 用户一轮的流程

1. 用户在听写页输入中文意思；Enter/下一个会保存上一题并清空输入框。
2. 听写结束后，用户在答题页填写答案，点「AI 判卷」。
3. 应用处理可本地判分的题，其余调用 DeepSeek/兼容 API；检查记录写入 `data/checks/<id>.json`，进度由它派生。
4. 结果页可以每词发音、重听本轮、重听本轮错题。
5. 需要模型判分时，API Key 缺失、网络失败或返回不完整会提示检查设置或重试。

## 规则与不变量

- **不要提前泄露答案**：`data/sessions/<id>.json` 含答案键；用户还没听写/填写时，不要把释义发到对话里。
- 新词本优先收未听过且未掌握的词；该词库的新词耗尽后改为循环复习。复习本收已答对、未标熟识的词。错题本收未掌握且 `wrong_count > 0` 的词，默认连对 5 次掌握。
- 默认连续答对 5 次后进入已掌握并生成复习日期。到期词优先入题，复习答错后用比正常少一次的连对次数恢复。
- 熟识标记按账号保存在设置中，在已掌握页可取消。熟识词退出新抽题和错题重练。
- 掌握进度由 `data/checks/*.json` 派生。已听词由场次的 `played_numbers` 派生，旧场次使用 `heard_count`，无需单独写入词本文件。
- `data/resets.json` 记录单词重置时间；重置只影响此时间之前的检查记录。
- 只有实际播放过的题才应计入（`heard_count`）；答题纸里多出来的题号会被提示并忽略。
- 不要直接修改 `data/words.json`；需要换词库时运行 `tools/build_words.py`。
- 不要删除用户 `data/sessions/`、`data/checks/`、`data/wordbooks/`；「清空学习记录」应通过应用/API 归档。
- 真实音色 / 语音问题交给用户试听；不要声称你听过音频。无英文语音时引导用 Edge 或安装 Windows 英文语音。

## 自定义词本

- 固定格式见 `docs/WORDBOOK_FORMAT.md`；JSON 是主格式，CSV 是导入便利格式。
- 导入后保存在 `data/wordbooks/<id>.json`，属于个人数据；`.gitignore` 已排除，不要提交。
- 每个词本生成新词、复习和全部来源，分别为 `custom_new:<id>`、`custom_review:<id>` 和 `custom_all:<id>`。
- 自定义词与内置词共用进度 / 错题本 / 已掌握；`data/books` 的 all 视图和全局错题本会包含自定义词。
- 导入接口：`POST /api/wordbooks/import`；删除：`POST /api/wordbooks/delete`；模板：`GET /api/wordbooks/template?format=json|csv`。
- 导入/删除后后端会 `reload_custom`；如果手工改文件，需要重启服务。
- 词本最多 10,000 词、2 MB；只收单个英文单词。

## MySQL 同步（可选）

- JSON 文件仍是主存储；MySQL 是可选的同步副本，不能因为 MySQL 故障影响本地听写。
- 配置在 `data/mysql.json`，包含数据库密码；**不要打印、提交或上传该文件**。
- 表：`dictation_sessions`、`dictation_checks`、`dictation_answers`、`dictation_settings`、`dictation_resets`、`dictation_wordbooks`；`payload` 列是完整 JSON。
- 设置页可测试连接、同步到 MySQL、从 MySQL 恢复；同步/恢复会覆盖目标，必须确认。
- 镜像写入是 best-effort；出错只记录到 `last_error`，不应让 API 报错。
- 相关接口：`PUT /api/mysql/settings`、`POST /api/mysql/test`、`POST /api/mysql/sync`、`POST /api/mysql/restore`。
- Android 应用里的 `127.0.0.1` 是手机自己；要连电脑的 MySQL 必须用电脑局域网 IP，并让 MySQL 允许远程连接。

## 服务器模式 / 账号

- 本地模式：无登录，JSON + 可选 MySQL 镜像。
- 服务器模式：`data/server.json` 为 `{"mode":"server"}`；`data/mysql.json` 指向服务器 MySQL；启动 `--host 0.0.0.0`。
- 账号在 `dictation_users`（username/password 明文/enabled/created_at），**没有注册页**；管理员手工插入。
- 登录成功发 `dictation_session` HttpOnly Cookie，token 在 `dictation_auth_sessions`；未登录访问 `/api/` 返回 401。
- 每个账号独立目录 `data/users/<username>/`，数据表按 `owner` 隔离；同一账号手机/电脑共享。
- 服务器模式必须登录；本地模式免登录。
- 密码按用户要求明文存储，公网部署必须 HTTPS；不要打印登录密码或 `data/mysql.json`。

## AI 判卷（DeepSeek）

- 应用内点「AI 判卷」；检查记录带 `"engine": "deepseek"`、`model` 和每题 `reason`。
- API Key 存在 `data/secrets.json`，**永远不要打印、复制或发送这个文件的内容**。
- 判卷时只发送还需要模型判断的单词、参考释义和用户答案。服务器可选 `shared_ai: true` 使用管理员提供的账号级共享连接。
- **AI 没有返回完整结果时直接报错，不 fallback 到本地匹配**；由用户重试。
- 相关接口：`PUT /api/ai/settings`、`POST /api/ai/test`、`POST /api/sessions/<id>/ai-check`。
- 结果页「重听本轮错题」：`POST /api/sessions/<id>/retry-wrong`，从该轮检查记录里取 wrong/blank/uncertain 的词新建一轮 `source: retry_wrong` 的会话；不会改动原轮次。

## 常用测试

```bat
python -m unittest discover -s tests -v
```

覆盖：种子复现、词频前 N、答题纸往返、五连对、错题本派生、重置、API、AI 判卷、自定义词本。

## 注意

- `data/words.json` 由 ECDICT 构建（MIT，见 `THIRD_PARTY_NOTICES.md`），收录四级、六级和雅思词。
- 普通词本用 COCA `frq` 排序。四六级听力词本使用 `tools/build_listening_frequency.py` 生成的原文词频表，资料来源和口径见 README。
- 浏览器 TTS 需要页面保持前台；应用已做后台自动暂停。
- 蓝牙耳机第一词前可能还在激活：用户可打开「耳机保活（蓝牙预热）」，应用用极低音量静音音频保持通道；系统静音也有效。
- 服务是单用户本地工具，不需要登录和 CORS。
