# 听写本

> 当前版本：v0.4.1 · [Releases](https://github.com/Doerrrr/Lession-Exerise/releases)

一个本地运行的「机器读单词、你写中文意思、AI 判卷」的听写工具。

- 四级 / 六级 / 四六级听力 / 雅思 / 全部词库 / 错题本
- 支持导入自己的 JSON / CSV 词本
- 每遍按词频练完未掌握的词，然后自动开始下一遍
- 听写页直接输入答案；按 Enter / 下一个自动保存上一题并清空
- 自动连读或「读完就停、按键下一个」
- 默认连对 5 次后安排间隔复习，熟识词退出抽题
- 检查结果可以每词发音，也可以一键重听本轮错题
- 本地先匹配参考释义和已判对的答案，其余由 DeepSeek 判卷
- 答题纸可以保存成 Markdown 作为备份
- 支持免登录本地模式和按账号隔离的服务器模式

## 截图

![听写页：内嵌答题输入框](docs/session-answer-box.png)

![答题页：AI 判卷、批量填写、导出答题包](docs/answers-ai.png)

![重听本轮错题：只重听这一轮答错的词](docs/retry-wrong.png)

![导入自定义词本](docs/settings-wordbooks.png)

## 下载

- **Windows EXE**（免安装 Python，双击运行）：[Dictation-v0.3.2-win64.exe](https://github.com/Doerrrr/Lession-Exerise/releases/download/v0.3.2/Dictation-v0.3.2-win64.exe)
- **Android APK**（Android 8+，arm64；含 MySQL 设置）：[Dictation-v0.4.1-android.apk](https://github.com/Doerrrr/Lession-Exerise/releases/download/v0.4.1/Dictation-v0.4.1-android.apk)

EXE 首次运行会在 exe 旁边创建 `data/`；如果目录不可写会改用 `%APPDATA%\Dictation\data`。APK 是自签名安装包，需要在系统里允许「安装未知来源应用」；数据保存在应用私有目录。

## 快速开始（源码运行）

1. Windows 双击 `start.bat`；其他系统运行 `python server.py --open`。
2. 浏览器会自动打开 `http://127.0.0.1:8765`（端口被占用时会自动换一个，以窗口里打印的地址为准）。
3. 在「本轮设置」里选词库、数量、模式，点「开始听写」。
4. 第一次播放前允许浏览器发声；如果浏览器拦截了语音，点一下「继续」即可。

关闭启动窗口或按 `Ctrl+C` 停止服务。数据都在 `data/` 里，复制整个文件夹即可备份。

## 一轮怎么用

1. **设置**：词库来源、词频范围、本轮题数、播放方式、间隔和语速。
2. **听写**：机器读英文单词，你可以直接在页面输入框写中文意思；按 `Enter` 或点「下一个」会自动保存上一题并清空输入框。也可以写在纸上，结束后再录入。
   - 默认不显示英文，纯听力；需要时可以打开「显示英文」。
   - 自动模式读完一个、等设置的间隔、自动读下一个。不想等时，点「下一个」或按 `→` / `N` 立即跳下一个。
   - 手动模式读完停住，按空格 / Enter 读下一个；`R` 重读，`←` 上一个，`→` / `N` 下一个，`Esc` 结束。
3. **答题纸**：结束后页面列出本轮真正播放过的词，填入中文意思。
   - 可以逐题输入，也可以点「批量填写」打开对话框，一次粘贴：
     ```
     1. 放弃
     2. 能力
     ```
4. **判卷**：点「AI 判卷」。应用先匹配空白、参考释义和之前已判对的相同答案，再把其余题交给 DeepSeek 判断。
   - 结果页可逐词播放发音，也可点「重听本轮错题」重听答错和未作答的词。
5. **继续**：返回听写，系统接着安排当前词库这一遍里尚未播放的词。

## 词本发音音频

词本和判卷结果页会预加载可见单词的音频。部署完整 Jenny 音频包后，听写默认预加载 Jenny。平常也可以通过英文语音列表选择设备上的音色。没有现成音频的词由设备语音朗读。

部署时可选生成音频包。用独立 Python 环境安装 `piper-tts==1.4.2` 和 `lameenc==1.8.1`，从 [Piper LJSpeech medium](https://huggingface.co/rhasspy/piper-voices/tree/613b6e5ad36ddca4e70e171957291483dc244d9f/en/en_US/ljspeech/medium) 下载 `en_US-ljspeech-medium.onnx` 和同名 `.onnx.json`。该音色的训练录音来自公有领域的 [LJ Speech Dataset](https://keithito.com/LJ-Speech-Dataset/)。

```bash
python tools/build_pronunciations.py --model /path/to/en_US-ljspeech-medium.onnx
```

生成的 `web/pronunciation/us-v1/` 随网站部署，网站进程直接读取音频文件。

### Jenny 音频包

在独立 Python 环境中安装 `azure-cognitiveservices-speech==1.53.1`、`numpy` 和 `lameenc==1.8.1`。创建支持 `en-US-JennyNeural` 的 [Azure Speech 资源](https://learn.microsoft.com/azure/ai-services/speech-service/get-started-text-to-speech)，在服务器私有配置 JSON 里设置 `key` 和 `region`，例如 `data/azure-speech.json`，并限制文件权限为 `600`。

```bash
python tools/build_pronunciations.py --jenny --speech-config data/azure-speech.json --output /path/to/staging/jenny-v1
```

工具按批生成内置词库的音频，并可续跑。生成后把含 `manifest.json` 的完整 `jenny-v1` 目录移到 `web/pronunciation/`。下一次加载听写设置时会启用 Jenny 音频包。Azure 密钥只用于生成音频。

## 导入自定义词本

支持把自己的单词表导进来，和内置词库共用复习、错题和掌握进度。

1. 打开「设置 → 自定义词本」。
2. 选择 JSON 或 CSV 文件；也可以先点「下载 JSON 模板 / CSV 模板」。
3. 点「导入词本」。
4. 回到「听写」页，在「词库来源 → 自定义词本」里选择刚导入的词本。

固定格式说明见 [docs/WORDBOOK_FORMAT.md](docs/WORDBOOK_FORMAT.md)。JSON 示例：

```json
{
  "format": "dictation-wordbook",
  "version": 1,
  "name": "我的新词本",
  "words": [
    {"word": "abandon", "translation": "放弃；抛弃", "phonetic": "ə'bændən", "frequency": 1000},
    {"word": "ability", "translation": "能力；才干", "phonetic": "ə'biliti", "frequency": 800}
  ]
}
```

CSV 示例：

```csv
word,translation,phonetic,frequency
abandon,放弃；抛弃,ə'bændən,1000
ability,能力；才干,ə'biliti,800
```

- 文件 UTF-8、最多 2 MB、最多 10,000 个词；只收单个英文单词。
- 导入后词本存在 `data/wordbooks/`（个人数据，已被 `.gitignore` 排除）。
- 每个词本都有日常听写和独立的复习入口，并参与全局错题本和已掌握。
- 删除词本不会删除历史听写记录。

## 听写与复习规则

- 每遍会练完所选词库中尚未掌握的词。未播完的词留在当前遍。播完后，下一次开始同一本词库的下一遍，之前答错或未答、仍未掌握的词也会再次出现。
- 复习本单独收录答对的词。尚未掌握的词按最近结果更新是否进入复习本。已掌握的词到期后优先复习。
- 默认连续答对 **5 次**后进入「已掌握」，2 天后安排复习。到期答对后，间隔依次为 5、10、20、40、80 天。
- 到期复习答错后，单词回到词库和错题本，默认再连对 4 次恢复掌握，次日开始复习。
- 标为「熟识」的词退出抽题，可在「已掌握」取消。「重新学习」会重置该词的累计进度。
- 每轮实际词表会保存在场次记录中，可从历史页面原样重听。

## 答题纸与检查

保存后文件在：

```
data/sessions/<场次ID>-answers.md
```

格式很简单，也可以手填：

```
1. abandon
   你的答案：放弃
2. ability
   你的答案：能力
```

答题页可以导出带场次 ID 和答案的 Markdown 备份。检查结果保存在 `data/checks/`。

## AI 判卷（DeepSeek）

- 在「设置 → AI 判卷」配置 API Key。默认模型是 `deepseek-flash`，Base URL 是 `https://api.deepseek.com`；也支持兼容的 `/chat/completions` 接口。
- 服务器管理员可以在 `data/server.json` 中设置 `"shared_ai": true` 并集中配置服务端 Key。默认由各账号配置自己的连接。
- Key 保存在私有的 `data/secrets.json`，不会回传给浏览器。请勿把该文件上传。
- 模型调用按用量计费，需要模型时，一轮发出一次请求。检查结果会显示本地判对、复用题数及模型用量。
- 模型结果不完整时保留答题进度并提示重试。

## 可选 MySQL 同步

默认仍然使用 `data/` 下的 JSON 文件。设置页的「MySQL 同步（可选）」可以把当前数据同步到 MySQL，作为查询/备份/换机恢复用；JSON 仍是主存储，MySQL 是可选副本。

- 在设置里填写 Host / 端口 / 用户 / 密码 / 数据库，保存后点「测试连接」。
- 「同步到 MySQL」会用本机 JSON 覆盖 MySQL 里的同步表（会先确认）。
- 「从 MySQL 恢复」会用 MySQL 覆盖本机 JSON（会先确认），适合换机或误删恢复。
- 启用自动同步后，新建轮次、保存答案、AI 判卷、重置、导入/删除词本都会尽量同步；MySQL 出错不会影响本地听写。

自动创建的表：

```
dictation_sessions      id, created_at, source_name, seed, count, heard_count, payload JSON
dictation_checks        session_id, applied_at, engine, correct, wrong, blank, uncertain, accuracy, payload JSON
dictation_answers       session_id, saved_at, payload JSON
dictation_settings      id, payload JSON
dictation_resets        word, reset_at
dictation_wordbooks     id, name, created_at, word_count, payload JSON
```

`payload` 是完整 JSON，方便恢复和直接查询。数据库密码只保存在本机 `data/mysql.json`，不会回传浏览器；这个文件已被 `.gitignore` 排除。

手机端（v0.3.2 APK）也可以设置：设置 → MySQL 同步，填服务器地址/用户/密码/数据库，保存并「测试连接」。如果电脑已经同步过数据，手机上点 **「从 MySQL 恢复」** 把服务器数据拉到手机；**不要**一上来点「同步到 MySQL」，那会用手机本地数据覆盖服务器。之后开启自动同步。

注意：Android 应用里的 `127.0.0.1` 指手机自己，不是电脑；连服务器请填服务器公网 IP。MySQL 5.7 可直接使用（采用 `mysql_native_password`，PyMySQL 可连接；5.7 的 `JSON` 列也支持）。

## 服务器模式（多账号）

默认仍是本地模式（免登录、JSON）。部署到服务器时可选多账号模式：

1. 在 `data/mysql.json` 填服务器 MySQL（建议专用 MySQL 用户，不要用 root）。
2. 在 `data/server.json` 写 `{"mode":"server"}`。
3. 启动 `python server.py --host 0.0.0.0 --port 8765`。
4. 在 MySQL 的 `dictation_users` 里加账号（没有注册页）：

   ```sql
   INSERT INTO dictation_users (username, password, enabled, created_at)
   VALUES ('alice', 'alice-pass', 1, NOW());
   ```

- 登录后每个账号的数据在 `data/users/<username>/`，并同步到 MySQL 的 `owner` 行；账号之间互相看不到。
- 密码按需求明文存储；公网部署务必套 HTTPS（Nginx/Caddy），并在反向代理里传 `X-Forwarded-Proto: https`。
- 手机、电脑都用浏览器打开服务器地址，登录同一个账号即可共享数据。
- `dictation_users` / `dictation_auth_sessions` 由程序自动建表；账号由管理员手工增加。
- 本地模式/EXE/APK 仍是免登录本地数据，不受服务器账号影响。

## 数据文件

```
data/
├─ words.json                 词库（ECDICT，构建后约 1.2 MB）
├─ settings.json              掌握阈值等设置
├─ secrets.json               DeepSeek API Key（本机私有，不要外发）
├─ sessions/                  每轮配置、词表、答案键、答题纸
├─ checks/                    检查记录 + 报告（进度由它们派生）
├─ wordbooks/                 导入的自定义词本（个人数据）
├─ mysql.json                 可选 MySQL 同步配置（含数据库密码，个人数据）
├─ resets.json                单词重置记录
└─ archive/                   「清空学习记录」时归档的旧检查
```

注意：`data/sessions/<id>.json` 里含正确释义（答案键），不要在看答案前自己打开。

## 语音

- 使用浏览器 Web Speech API，优先选择英文自然音色（如 Microsoft Aria / William / Jenny）。
- 推荐用 **Edge**；Chrome 也可以。Windows 自带的英文语音通常可用。
- 如果下拉框没有英文语音：Windows 设置 → 时间和语言 → 语音 → 添加英文语音，然后刷新页面。
- 如果蓝牙耳机在第一个词前还没激活，打开「耳机保活（蓝牙预热）」；应用会用极低音量的静音音频保持音频通道，系统静音也有效。也可以先点「试听语音」预热。
- 页面切到后台会自动暂停，避免漏词；回到页面后按空格继续。
- 如果第一次播放提示 `not-allowed`，点「继续」重试，或在设置里换一个英文音色。
- **Android**：系统 TTS 需要可用的 TTS 引擎和英文数据。如果提示无法播放，打开「设置 → 语音诊断 → 打开系统语音设置」，安装/启用 Google 文字转语音并下载英文语音；也可以先点「试听」。
- Android 11+ 的清单已声明 `TTS_SERVICE` 可见性；如果仍然失败，通常是系统里没有 TTS 引擎或英文数据，不是应用没有调用。

## 词库说明

- 释义和音标来自 [ECDICT](https://github.com/skywind3000/ECDICT)（MIT）。内置共 7,633 个词，四级 3,846、六级 5,406、雅思 5,038，重合词共用词条。
- 普通词本按 ECDICT 的 COCA 词频顺序。四级听力来自 [2021–2025 四级听力原文](https://github.com/yiyisheh/CET4-vocabulary/tree/554387c984718cbc504171ad65d694e8c7a6a870/corpus/listening) 的 21 套，六级听力来自 [2016.12–2025.12 六级听力资料](https://doi.org/10.5281/zenodo.20474009) 的 38 套。
- 听力词表过滤答题说明、朗读人标记及重复原文，按原词形统计。收录在至少两套原文中出现、且能匹配站内释义的单词，四级 1,279 个，六级 2,346 个。可在「听写」中按听力词频取前 N 个，也可在「词本 → 全部」按范围查看和导出词频。
- 构建命令如下。两个输入目录只需包含对应听力原文，词频表记录了使用的版本与文件名。

  ```sh
  python tools/build_words.py
  python tools/build_listening_frequency.py --cet4 /path/to/corpus/listening --cet6 /path/to/cet6/transcripts
  ```

## 测试

```bat
python -m unittest discover -s tests -v
```

## 当前版本没有做

- 拍照 OCR 检查
- 多词短语 / 派生词自动展开

需要的话可以在下一版加。

## License

- 应用代码：MIT，见 [LICENSE](LICENSE)。
- 词库数据：ECDICT，MIT，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

