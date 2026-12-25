# WordStudy · 英语单词学习终端

> 一个跑在 Windows 终端里的英语单词学习工具：**FSRS 间隔重复排程 + Edge TTS 美式发音 + 14 本主流词书 + 雅思阅读训练**。
> 全键盘操作、无图形界面依赖，背诵、复习、听力、拼写、阅读一个窗口搞定。

<p>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10%2B-blue">
  <img alt="Platform" src="https://img.shields.io/badge/Platform-Windows-0078D6">
  <img alt="License" src="https://img.shields.io/badge/License-MIT-green">
  <img alt="Scheduler" src="https://img.shields.io/badge/FSRS-6-orange">
</p>

**简体中文** | [English](README.en.md)

---

## 界面预览

<p align="center">
  <img src="docs/screenshot-menu.png" width="600" alt="WordStudy 主菜单">
  <br>
  <img src="docs/screenshot-quiz.png" width="600" alt="WordStudy 看英选中答题界面">
</p>

---

## 功能一览

### 五种学习方式

| 模式 | 做法 | 适合 |
| --- | --- | --- |
| 看英选中 | 看单词 + 听发音 → 从 4 个中文释义里选 | 学新词 |
| 看中选英 | 看中文释义 → 从 4 个英文单词里选 | 日常复习 |
| 看中拼写英 | 看中文 → 逐字符敲出英文拼写 | 强化拼写 |
| 听音选中 | 只听发音 → 选中文释义 | 听力训练 |
| 自由练习 | 先选词源（**新导入 / 正常复习**），随机抽词练，**不写入复习计划** | 顽固词突击 |
| 句子训练 | 句子填空、句子听力、中译英；按初级 / IELTS 难度、按熟悉度加权抽取缓存例句，一个词有几个常考义项就列出几句 | 从认识单词到理解和使用单词 |

选择题在题干出现后等待 2 秒再统一显示全部选项，留出回想时间；正确项位置会自动打乱；答错立刻公布答案，并按对错与答题速度自动折算成 FSRS 评分（无需手动选择难度）。

### FSRS 智能复习
- 基于 [py-fsrs](https://github.com/open-spaced-repetition/py-fsrs) 的稳定性 / 难度模型，而非固定间隔表
- **当天导入且未学的新词优先**：会进入当天模式 1–4 的学习队列；当天已正式复习过的词不会重复出现
- **每轮新词 + 复习最多 60 词**：当天未学的新词优先，其次是历史未学新词，剩余名额给到期复习词并按错题次数从多到少优先安排；不再从非到期已学词中补足，因此同一天再次学习只会继续消化剩余到期词
- 答错 → `Again` 立即重排；答对但超时或重听 → `Hard`；正常答对 → `Good`
- 新词首次答对固定次日再见，第二次起完全交给 FSRS
- 目标记忆保持率可调（默认 **0.90**），最大间隔 3650 天，顽固词自动标记
- 自由练习数量（默认 30）可调，只影响模式 10 与兜底练习；模式 1–4 只安排新词与到期词，每轮最多 60 词

### 内置词库
`word_learn.db` 随仓库提供，开箱即用：

| 类别 | 词书 |
| --- | --- |
| 考研 | 2024 / 2025 / 2026 考研词汇、红宝书、大纲 5530、核心 2700 |
| 四六级 | 四级大纲 5278、六级大纲 5278、四级 / 六级核心 2700 |
| 雅思 | 新东方雅思 7000 |
| 高考 / 中考 | 高考 3500、中考核心词汇 |
| 通用 | Oxford 3000 / 5000、COCA 20000 高频词 |

共 **14 本词书、20,780 个词条、7.2 万条词书关联**。支持中英文模糊搜索词书、按级别（小学 → 雅思）筛选、分页浏览，并自动记住上次选中的词书。

### 发音与听力
- 使用 **Edge TTS** 在线合成美式发音（`en-US-AriaNeural` / `en-US-GuyNeural`）
- 合成结果按 `语音|语速|文本` 缓存到 `data/tts_cache/`，同一个词只合成一次，断网也能复播
- 支持语速调节、例句朗读、今日单词循环播放，以及内置的英文小故事（《小王子》《三只小猪》等）

### 雅思阅读训练
- 真题式训练流程：选套题 → 分栏阅读原文 → 逐题作答 → 判分 → 错题回顾
- 终端阅读器左侧原文、右侧释义栏，**鼠标双击单词即查释义**
- 离线词库没有释义时自动联网查询（有道词典），查到后写回 `word_learn.db`，下次直接离线可用
- 覆盖单选、多选、T/F/NG、Y/N/NG、匹配、分类、摘要填空、句子/表格/图示填空、简答等题型
- 题库不随仓库分发，运行 `python import_reading.py` 从 [hwttop5/ielts-reading-past-papers](https://github.com/hwttop5/ielts-reading-past-papers) 下载并导入 200+ 篇、约 2800 题

### 每日单词短文（8.6）
- 在「8. 雅思阅读训练」里选 `6` 进入，按 **今日新学 → 今日复习 → 近期薄弱** 的顺序挑 15 个目标词，生成 **120–150 词**的雅思风格短文
- 优先从本地真题库截取约 150 词的素材，命中足够目标词时让 AI 改写融入全部目标词；命中不足则用 AI 自拟，避免生硬拼接
- 非目标词限制在「你已学过的词（按添加时间倒序，新词优先）+ COCA 高频基础词（前 3000）」范围内；生成后自动统计超纲词，超过 2 个会要求 AI 修正一次
- 每篇带中文翻译和「每个目标词一句原文例句」；生成后会校验覆盖率与长度，缺词或超长时自动修正一次
- 短文在 8.1 同款分栏阅读器中打开：**鼠标双击单词，右侧显示中文释义**；离线词库没有释义时自动联网查询并写回 `word_learn.db`
- **每天只生成一次**，结果缓存进 `study.db` 的 `daily_passage` 表，之后打开直接查看；菜单 `2` 可显式重新生成
- 使用 DeepSeek（`deepseek-flash`，即 V4.1 Flash）OpenAI 兼容接口，Key 在菜单 `4` 里设置，会先联网校验再保存；粘贴时混入的反引号、空格和终端颜色控制字符会被自动清理。Key 只写入本机 `user_config.json`，界面只显示掩码；也可用环境变量 `DEEPSEEK_API_KEY`。`user_config.json` 已在 `.gitignore` 中，**不会提交到 GitHub**

### 错题本
答错的词自动进错题本，可按「今日 / 全部」查看，也可以只针对错题重练，练完仍按 FSRS 更新。

### 找词与导入
- 精准搜索：精确匹配优先，其次前缀匹配，不再把「包含关键词」的词全部倒出来
- 多选添加（如 `1,3,5`），一键加入学习列表
- **PDF 词表导入**：从 PDF 中提取英文单词，只用单词本身在本地词库中匹配，直接把本地词条加入学习列表（标记为今日新词），不覆盖本地释义；词库没有的单词跳过，自动跳过页码、音标和页眉页脚

### 进度与配置
主菜单直接显示学习列表总数、今日到期、待学新词、今日导入必学数，以及本次「新词 + 到期复习」的总词数；自由练习数量、目标保持率、TTS 语速都在「9. 其他设置」里改，写入 `user_config.json`。

---

## 快速开始

**环境要求**：Windows 10/11、Python 3.10+、可联网（首次合成语音、导入阅读题库）

```bash
git clone https://github.com/StarShine761/WordStudy.git
cd WordStudy
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

启动方式（任选其一）：

```bash
start.bat                  # 推荐：自动设置 UTF-8、彩色输出，并把窗口调到 72×34 居中
study                      # 目录加入系统 PATH 后，在任意终端直接启动
.\.venv\Scripts\python.exe study.py
```

首次进入程序：

1. 选 `9` → `9.1` 搜索并添加单词（可先选词书，程序会记住你的选择）
2. 选 `1` 开始学新词，答错的词会自动进错题本
3. 之后每天打开程序，按主菜单提示的「今日到期」复习即可

主菜单顶部实时显示学习列表总数、今日到期、今日新词进度和待学新词；各选项含义见上方「功能一览」，运行效果见「界面预览」。

主菜单新增 **5. 句子训练**：选择初级简单句或 IELTS 难度句，再选择句子填空、句子听力或中译英。抽词按熟悉度加权：FSRS 稳定性越低、遗忘次数越多、真题频次越高的词越容易被抽到，已掌握的词仍保留少量出现概率。子菜单「7. 设置免练单词」可把主观上已经掌握的词排除出句子训练。子菜单提供四维能力仪表盘，分别展示 FSRS 单词记忆、语境填空、句子听力和中译英表现，并统计近 7 天训练趋势。练习记录写入现有 `study.db` 的 `sentence_practice_log`，不会修改 FSRS 卡片状态。第三阶段增加「智能语境复习」：按单词 + 练习模式分别追踪掌握度，答对后按 1 / 3 / 7 / 14 / 30 天递增间隔，答错则连续正确次数归零并安排次日复习；到期队列优先展示更早到期、连续正确较少的项目。例句仍只是练习素材，不会被拆成大量 FSRS 卡片。首次使用前先运行 `python sentence_examples.py --limit 20` 生成并缓存例句。

例句按**义项**缓存：`word_examples` 以 `(voc_id, level, sense_key)` 为唯一键，每个常考义项在初级 / IELTS 两个难度各存一句，并记录该义项在雅思阅读真题里出现的次数；抽到一个词时会把它的所有常考义项的句子一起列出来，智能语境复习也按义项分别计算间隔。中译英只看**目标词**是否写对：允许 `company / companies` 这类词形变化，其他单词和语法不影响对错。不完全一致时输入 `a` 可查看时态和语法提示，但提示不改变判定。提示结果缓存到 `translation_grade_cache`，相同答案不会重复计费，接口不可用时只显示错误、不影响对错。`python ielts_corpus.py --top 100` 会从本地雅思阅读真题（`data/ielts_reading_src`）里抽出已学词的真实句子，供判断哪些义项常考；准备好义项例句 JSON 后用 `python sentence_examples.py --import-senses 文件.json` 写入缓存（不调用 AI）。

---

## 项目结构

```
WordStudy/
├─ study.py         # 主程序：菜单、学习模式、发音、错题本、设置
├─ srs/                  # FSRS 排程核心
│  ├─ scheduler.py       #   评分映射 + 排程引擎
│  ├─ queue.py           #   新词 + 到期复习（每轮上限 60，按错题次数优先）的会话组装
│  ├─ quiz.py            #   干扰项生成
│  ├─ store.py           #   学习记录读写
│  └─ schema.py          #   数据库表结构
├─ wordstudy/            # 可安装的包入口（兼容旧引用）
├─ reading_viewer.py     # 终端阅读器：左右分栏、鼠标双击查词
├─ reading_exam.py       # 答题界面：单页滚动、作答与判分
├─ reading_practice.py   # 套题选择、阅读会话、错题记录
├─ daily_passage.py      # 8.6 每日单词短文：选词、真题取材、DeepSeek、缓存
├─ import_reading.py     # 下载并导入雅思阅读题库
├─ rebuild_vocab_db.py   # 从开源词表重建 word_learn.db
├─ meaning_format.py     # 释义按词性拆行排版
├─ word_learn.db         # 词库：14 本词书 / 20,780 词
├─ requirements.txt
├─ start.bat / start.ps1
└─ test_*.py             # 单元测试
```

## 数据文件

| 文件 | 是否入库 | 说明 |
| --- | --- | --- |
| `word_learn.db` | | 词库，随仓库提供 |
| `study.db` | | 你的学习记录：学习列表、FSRS 状态、错题本、阅读题库、作答日志、每日短文缓存 |
| `user_config.json` | | 个人设置：自由练习数量、语速、DeepSeek API Key 等（仅本机） |
| `data/` | | 备份、原始词表、TTS 缓存、阅读题库源文件 |

`study.db`、`user_config.json`、`data/` 已写入 `.gitignore`，学习进度不会被提交。想从头开始，删掉 `study.db` 即可。

## 词库来源与重建

`word_learn.db` 由 `rebuild_vocab_db.py` 从以下开源词表生成：

- [exam-data/NETEMVocabulary](https://github.com/exam-data/NETEMVocabulary)、[exam-data/CETVocabulary](https://github.com/exam-data/CETVocabulary) — 考研 / 四六级大纲词汇
- [RealKai42/qwerty-learner](https://github.com/RealKai42/qwerty-learner) — 红宝书、雅思、牛津、COCA 等词书
- [skywind3000/ECDICT](https://github.com/skywind3000/ECDICT) — 音标与释义补全

```bash
python rebuild_vocab_db.py      # 重建词库（旧库自动备份到 data/backup/）
python import_reading.py        # 下载并导入雅思阅读题库
```

词条内容的版权归各词表 / 词书原作者所有，本仓库仅做格式整合，仅供个人学习使用。

## 常见问题

**发音没有声音？**
`edge-tts` 首次合成需要联网；确认系统默认音频设备正常。合成过的词会缓存，之后可离线播放。

**中文或表情乱码？**
请用 `start.bat` 启动（自动切 UTF-8 + VT 色彩），或在 PowerShell 里先执行 `chcp 65001`。

**提示找不到 `word_learn.db`？**
确认克隆完整（该文件约 15 MB），或运行 `python rebuild_vocab_db.py` 重新生成。

**支持 macOS / Linux 吗？**
不支持。程序依赖 Windows 控制台 API（`ctypes` + `winmm`）实现居中排版、鼠标查词和音频播放。

**如何加更多词书？**
把词表整理成 `data/wordlists/` 下的 JSON，或改 `rebuild_vocab_db.py` 的源列表后重建；也可以在程序里用「9.1 → 2. 从 PDF 导入单词」临时补充。

**要学的单词词库里没有怎么办？**
不用手工改数据库：在「9.1 → 1. 直接搜索单词」里输入该词，程序会自动把它新增到本地词库并加入学习列表。「9.1 → 2. 从 PDF 导入单词」只匹配本地词库已有的词，词库没有的词会被跳过并列出。

## 测试

```bash
.\.venv\Scripts\python.exe -m unittest test_choice_prompt.py test_meaning_format.py tests.test_sentence_examples tests.test_sentence_practice tests.test_progress_dashboard
```

## License

代码以 [MIT License](LICENSE) 发布。词库与雅思阅读题库内容版权归原始来源所有。
