# Review recipes

How to turn stage-3 requests into `km.py` calls. JSON goes into a temp file passed as `@file`.

## Timing edit ops (`KM edit <job> @ops.json`)

Line indices are **0-based timing lines** (stage-3 table number − 1); times are seconds (`t`) or
milliseconds (`ms`). Several ops can go in one list; checkpoints are kept monotonic afterwards.

| op | fields | use for |
|---|---|---|
| `shift_all` | `ms` | whole song early/late |
| `shift_lines` | `lines: [i…]` or `from`,`to`, `ms` | one line / a passage early/late |
| `set_line_span` | `line, start, end` | stretch/squeeze a line into a new range (linear); an untimed line (no timestamps, e.g. an English line the recognizer missed) is distributed evenly over the range — use the synced lyric line's time as the anchor, not a guess |
| `set_char` | `line, char, cp?, t` | move one checkpoint (char 0-based, cp = mora index) |
| `shift_chars` | `line`, `chars: [first, last]` (0-based, inclusive; omitted = whole line), `ms` | move some characters of a line (checkpoints + release) without touching their neighbours |
| `add_checkpoint` | `line, char, t` | one more rhythm checkpoint on a character — the count is resolved on the current project (±1 is server-relative, safe after stale UI reads) |
| `remove_checkpoint` | `line, char` | drop the last checkpoint of a character (floor 1; `0` = no-mora form is only via `set_check_count`) |
| `set_check_count` | `line, char, count` | exact checkpoint count (0–16; growing appends `^` pause placeholders, shrinking merges the ruby tail) |
| `set_line_end` | `line, t` | when the last syllable is released |
| `set_pause` | `line, char, t` (`t: "auto"` = last voiced moment from the vocal stem; `t: null` removes) | breath / release after a syllable inside the line |
| `set_word_links` | `line`, `chars: [first, last]` (0-based inclusive) | make that run one word / ruby group — merge with one call, split by calling once per part; the links flip, and the character that starts a *new* word gets a checkpoint interpolated from its neighbours when it had none (after `word_level` it always has none — without this the wipe runs straight through the split and the split looks like it never happened) |
| `set_word_ruby` | `line`, `chars: [first, last]`, `reading` (`""` clears) | rewrite a word's reading (split across its characters with the engine dictionary, `^` fills short check counts); check counts / timestamps are left untouched |
| `word_level` | `line` / `lines` / `from`+`to` (omitted = whole song) | Latin-script text: make every whitespace-delimited word **one group with a single checkpoint on its first character** — the review page then edits whole words instead of single letters, and each word wipes as a unit. Drops the per-letter times inside each word (merged into the word's first character); the line's last character keeps one checkpoint **one character-cell before the release** (not *at* it — a checkpoint equal to `sentence_end_ts` gives that glyph a zero-width window, and the final letter turns in a single frame instead of wiping) |
| `smooth` | optional `lines`, `strength` (0.5), `max_ms` (80) | 平滑走字: even wipe speed inside phrases |
| `split_line` | `line`, `char` (first character of the new line, 0-based) | a timed line wider than the frame (qa 「超出画面宽度」); timing kept, stage-1 line split too |
| `set_singer` | `lines`, `singer` (SUG singer id or name from `timing/timed.json → singers`), optional `chars: [first, last]` (0-based, inclusive) | duet re-assignment after timing; part of a line (a trio entering mid-line) |
| `add_singer` | `name`, `color` | a new singer, e.g. 「A＆B」 for parts sung together (also add it to `song.singers` with `set --song` so it gets its colour) |
| `set_ruby` | `line, ruby: [[start, end, "かな"]]` or `inline: "漢字(かな)"` (UtaTen inline syntax, plain text must equal the line) | fix a reading; timing is kept when the text is unchanged, otherwise `KM realign <job> --lines i+1` |
| `set_text` | `line, text` | fix lyric text after timing: equal length → same times; length change → chars before the edit keep their times, the rest spread linearly over the line's old span; ruby spans shift / truncate with the edit (stage-1 line text is synced too) |

Payload of a page `prompt` includes `t` (playhead seconds) and `active_line` (0-based line being
sung at the playhead) — use them for "这句 / 这里 / 刚才那句".

| user says | do |
|---|---|
| 第 12 行晚了 0.2 秒 / 第 12 句慢了 | `[{"op":"shift_lines","lines":[11],"ms":-200}]` |
| 整体字幕慢半拍 | `[{"op":"shift_all","ms":-150}]` (ask how much if unclear; 0.1–0.2 s typical) |
| 这句结尾拖太长 | `set_line_end` at the last voiced moment (look at `qa` / vocal waveform) |
| 副歌第二句走字太快 | find the line, `realign --lines N` with a wider `--window` |
| 英文歌词和前后几句的轴乱了 | compare line starts with the synced reference (`ne-*`); `realign --lines N --window <ref start − 0.3>,<next ref start>` per wrong line (`--english` only without a reference) |
| 整首英文歌的轴 | `song.language` = `en` before `analyze`; pick a word-level candidate (`has_verbatim`); `timing` then times every word from it / the English recognition (no aligner); `realign --lines N --english` redoes single lines |
| 歌词里有错字 / 标点（it,ll · all., · word ,） | `lines --fix-char N:pos=’` (0-based position; `N:pos=` deletes); find positions with a scan |
| 英文行没有时间戳（识别失败 / Ooh Woo 语气词） | measure the constant offset of the synced lyric (`timed start − t` over the timed lines, median), then `edit` `[{"op":"set_line_span","line":i,"start":t+off,"end":next_t+off-0.15}]` — the line is distributed evenly; report it as an anchor, not an alignment |
| 素材分辨率 / 帧率低（720×720@24 的 VR 单眼录像等） | `mv-clips JOB --enhance --only-used`（RIFE 补帧 ×2 + Real-ESRGAN 超分 ×2，串行、可续跑；全程长录像别跑，太贵） |
| 英文行太长 | before timing: `lines --split-long 17` (Latin letters count half; splits at a comma near the middle) + Latin font override; after timing: `edit` `split_line` at the comma |
| 英文一行二三十个字块，每个字母一块根本拖不动 | `edit` `[{"op":"word_level"}]`（整首）或带 `lines` 只改几行：每个单词成一个组、只在词首字留一个检查点，字块轨 / 词轨都变成「一词一块」，走字也变成整词连续擦过。**词内各字母原有的独立时间会被合并到词首字**——手工逐字母调过就先说明代价再动 |
| 走字在每行末尾停住，最后几个字一起蹦出来 | 反解来的轴（卡拉OK 视频 / 字幕文件）常常缺行尾字的时间戳 → 见下面「行尾未点亮的字」 |
| 一句歌词被拆成两行、两行之间几乎没有空隙 | 见下面「合并被拆开的短句」（合并后要确认没超画面宽度） |
| 用游戏实况 / PV 卡点剪辑做背景 | `mv-clips --search` → `--add URL --sections a-b,…` → `--sheet` (look) → `--exclude` → `mv --kind montage --preset game_montage` |
| 长镜头 / 官方 PV 整段拼成背景（不剪碎） | `oped <job> --add URL\|路径 [--section A-B] [--speed X]` → `--list`（看对齐与空隙）→ `--render`，再 `{"background":{"type":"oped"}}` |
| 背景上要有频谱可视化 | `{"background":{"visualize":true}}` —— 三种模式通用；叠加方式 `visualize_mode`: `auto` / `overlay` / `dim` / `blur`（视频 / OPED 背景），混剪 / 可视化设计则用 `visualize:false` 去掉设计里的频谱层 |
| 素材画质不够，直接叠频谱看不清 | `visualize_mode`: `dim`（背景变淡）或 `blur`（毛玻璃，只糊图案覆盖到的区域）——`auto` 会按素材分辨率 / 帧率自己判 |
| 频谱要和画面配（位置 / 大小 / 形状） | `mv <job> --overlay @spec.json` 写 `render/overlay_spec.json`（普通图层集：环形、贴底条带、几处分散的小块都行），`--overlay` 单独用看当前那份 |
| 一批图要按顺序、正好铺满歌曲某一段 | 手写卡点计划：小节网格吸附乐句边界、帧数精确填充，逐张渲染成段视频再 `KM oped` 拼接（见 segment-editing.md §1） |
| 图片幻灯片配慢速推拉看着抽搐 / 抖动 | 别用 ffmpeg `zoompan`（采样窗整数像素台阶）；逐帧浮点渲染（PIL AFFINE + rawvideo 管道，segment-editing.md §2） |
| 频谱只出现在某一段（其他段不要） | `kmlib.mv.render_overlay` 单独渲染黑底频谱，只对目标段 screen 混合（两侧 `format=gbrp`，RGB 下混合），段文件里补上歌曲音轨（segment-editing.md §3） |
| 视频段 + 自制图片段拼成一个背景 | 各段写成视频文件，带歌曲音轨才能自动对齐（无音轨用 `--shift`）；`KM oped --add` 依次添加；段内容重做过就 `--render --force`（segment-editing.md §4） |
| 两首歌别用同样的镜头 | `mv-clips <job2> --avoid-from <job1>` |
| 走字不够平滑 / 忽快忽慢 | `edit` `[{"op":"smooth"}]` (strength 0.5, ≤ 80 ms per checkpoint; again for more) |
| 打轴后想对着波形逐行细调（起唱/收尾/换气差几十毫秒） | `KM wavecheck <job> [--lines 3-12] [--pad 2]` → 逐张读 `timing/wavecheck/line_NN.png`（人声时频图 + 当前轴 + 能量/门限曲线，`axis.json` 同数据）判读 → `edit` 修正 → 同批 `wavecheck` 复核；整行错位先 `realign`。字亮起对辅音起音、换气对谱图空档、收尾盖到谐波真正结束（混响拖尾不算），贴「下行起」灰线的谐波是下一行 |
| 第 3、5、8 行是合唱 | page: select the line numbers, click both singers, 「设为」; chat: `KM singers`/`set_singer` with a 「A＆B」 singer |
| 「明日」应该读 あした | `set_ruby` on that line（文本没变时时间轴保留，一般无需 realign；页面行表的 ✎ 可直接改） |
| 第 3–6 行是美雲唱的 | before timing: `lines --singer 3-6=mikumo`; after: `set_singer` with the SUG id |
| 这句后半是三个人合唱 | `add_singer` (once) + `[{"op":"set_singer","lines":[11],"singer":"A＆B＆C","chars":[2,7]}]` |
| 按这个字幕 / 歌割り分歌手 | `singers JOB --from parts.ass` (or the パート分け URL) → read `need_map` → re-run with `--map "#ff2125=A" --map "#000000=和声" --map "#ffcc00=-"` |
| 合唱部分用拼色 / 只分三种颜色 | `set --song` with singers `[{"name":"A","color":"#FF8A1E"},{"name":"B","color":"#A04BFF"},{"name":"和声","color":"#CF6A8E","colors":["#FF8A1E","#A04BFF"]}]`, then `singers … --map` members-together keys to 和声 |
| 投屏看着字幕慢半拍 | `KM export <job> --cast-delay 300 …` (picture leads by 300 ms; default 200) |

## 行尾未点亮的字 (trailing characters without timestamps)

反解来的时间轴（从卡拉OK 视频的擦除进度、或某些 LRC / 字幕源导入）经常只覆盖到行中段：一行的
最后 2–6 个字的 `timestamps` 是空的。引擎对没有时间戳的字只能「跟着前一个字亮」或「到行尾才亮」，
看起来就是**走字提前停住、最后几个字一坨蹦出来**——很容易被误判成「轴整体偏慢」。

- 自查：`timing/project.sug` 里 `characters[].timestamps == []` 的字占比，正常应为 0。
- 补齐：取最后一个有点亮时刻的字 `t0` 与行尾 `T`、空字数 `k`，
  `cell = (T - t0) / (k + 1)`，第 m 个空字 = `t0 + cell * m`。用 `k+1` 而不是 `k`，最后一个字
  才留得住一格余量、不会正好压在行尾。补完 `KM qa` 复核。
- 补完 `qa` 里英文行的「语速过快」会变多，那是**口径变化**（之前压根没把这些字算进去），不是
  质量退化：拉丁字母 11–14 字/秒 ≈ 3–4 音节/秒，属正常演唱。

## 合并被拆开的短句 (merging lyric fragments)

有些歌词源把一句话拆成两行甚至三行，行间几乎没有空隙——显示上就是每 1–2 秒跳一次行。
合并判据，三条都要满足：

1. **间隔无缝**：`gap = next.start − line.end` ≤ ~0.2 s（用 `timing/timed.json` 逐行算）。
2. **合并后不超画面宽度**：先量再并。`render/web_layout.json` 的 `lines[i].box[2]` 是引擎算出的
   行宽（含字距），两行相加 + 一个空格 ≈ 合并后宽度；超过画面宽 `w` 就不能并。并完再刷新一次
   布局看 `overflow` 复核。
3. **时长合理**：合并后的行不该明显长于全片其他行——一行挂太久观感更差。

实现没有现成的 merge op，写脚本跑在**派生工程**里（别动用户正在调的原工程）：

```python
merged = build_project([{"text": A_text + " " + B_text, "ruby": None}]).sentences[0]
for k in range(len(A.characters)):                 # A 的字按位搬时间
    _copy_char_timing(merged.characters[k], A.characters[k])
for k in range(len(B.characters)):                 # 中间那格空格留空，B 接在后面
    _copy_char_timing(merged.characters[len(A.characters) + 1 + k], B.characters[k])
for ch in merged.characters[:-1]:                  # 只留行尾那个字做句尾
    ch.is_sentence_end = False
    ch.sentence_end_ts = None
project.sentences[ia] = merged
del project.sentences[ib]
```

**合并对从后往前处理**（否则行号错位）；建完对新行再跑一次 `word_level` 重建词组，然后
`save_project` + 刷新视图。每个词的时刻合并前后完全一致，所以轴不用重打。
`build_project` 出来的字符数必须正好等于「A 的字数 + 1 + B 的字数」（A 尾部 / B 头部的空白先
剥掉，再把两段的首字逐字比对一遍）——对不上就说明文本被规范化过，直接报错退出，别硬写。

## 分离档位与设备

`analyze`、`timing` 和 `export` 均接受 `--separation auto|quality|speed`。新工程默认自动优先质量，手动选择写入工程。

| 档位 | 模型 | 适用情况 |
|---|---|---|
| 质量 `quality` | [Mel-Band RoFormer Deux](https://huggingface.co/becruily/mel-band-roformer-deux)，约 435 MB | 人声和伴奏分别输出。44.1 kHz、双声道、每段 573300 采样、50% 重叠。使用模型直接输出的伴奏。 |
| 速度 `speed` | [UVR-MDX-NET Inst HQ 4](https://huggingface.co/nomadkaraoke/public_uvr_models/blob/main/UVR-MDX-NET-Inst_HQ_4.onnx)，约 59 MB | ONNX，按 30 秒分段，适合低内存电脑或用户指定快速处理。 |

自动选档考虑可用内存、处理器和运行环境。优先用用户提供的伴奏。需要加速时按 [硬件加速路线](../SKILL.md#hardware-acceleration--可选加速路线) 核对兼容性，具体配置由 Agent 根据本机情况决定。
质量档权重遵循作者的 [CC BY-NC 4.0 许可](https://huggingface.co/becruily/mel-band-roformer-deux)。音频在本地处理。

换伴奏时可直接用 `KM export <job> --kinds onoff --separation quality`。只换档位不会使画面过期。
现场版需保留原有欢迎词、应援和无词段的混音，换模型后复用原来的切点和渐变。4K 双音轨版单独换第二音轨，保留原画、
原声、字幕和字体。片头已有下方署名时可用 `{"studio":{"intro_top_until":10},"title":false}` 将片头歌词页移到上方。

## Style patch (`KM style <job> @patch.json`)

```json
{"template": "neon", "effect": "glow", "ruby": true, "title": true,
 "overrides": {"font_size_px": 110, "letter_spacing_px": 6, "line_y_margin_px": 80},
 "singer_styles": {"mikumo": {"color": "#8E7CFF"}},
 "background": {"type": "color", "color": "#101426"}, "resolution": "1920x1080", "fps": 60}
```

`style` merges `overrides` / `singer_styles`, rewrites the page's overlay style and keeps the job's
other options. Re-run `KM previews <job>` only when the user wants to compare galleries again.

Templates (`template`): `moonlight` 月光圆体 · `classic` 经典卡拉OK · `tactic` TACTIC 蓝白发光 · `sakura` 樱色偶像 ·
`neon` 霓虹夜 · `mincho` 明朝·抒情 · `anime_op` 动画 OP 风 · `minimal` 简洁白.

Effects (`effect`): `starlight` 星光扫字 · `classic` 淡入淡出 · `utopia` 柔光擦色 · `char_fade` 逐字浮现 · `glow` 辉光 ·
`sparkle` 星光闪烁 · `petal` 花瓣飘落 · `scanline` 扫描光 · `zoom_pulse` 跳动放大 · `notes` 音符飘出 ·
`wave` 波浪 + 粒子消散.

### 样式搭配与分唱检查

新工程和未指定风格的改版优先试带特效的组合。根据现场的亮暗、镜头速度与字形密度选择。保留已确认的分唱和时间点。

| 画面 | 可先比较的模板与效果 | 检查重点 |
|---|---|---|
| 明亮舞台、多人演唱 | `moonlight` 配 `starlight` 或 `sparkle` | 深色外边在白背景上清楚，星点避开注音 |
| 抒情、叙事 | `mincho` 配 `feather` 或 `utopia` | 细笔画、放大时的注音间距 |
| 电子、快切 | `neon` 配 `scanline` 或 `tactic` 配 `wave` | 发光与相邻字分开，快速换句时仍看得清 |

在旧工程启用分唱预告的示例补丁如下。写入 JSON 文件后用 `KM style <job> @patch.json` 应用。

```json
{"template":"moonlight","effect":"starlight","singer_tints":true,
 "overrides":{"font_size_px":88,"ruby_font_size_px":38,"ruby_gap_px":6,
              "stroke_width_px":10,"stroke2_width_px":4,"ruby_stroke_width_px":5,
              "ruby_stroke2_width_px":2,"shadow_offset_x":1,"shadow_offset_y":2}}
```

新建工程会保存 `singer_tints: true`，更换模板仍生效。`--like` 沿用源工程设置。显式设为 `false` 可恢复模板自身的待唱色。
在 `song.singers` 里按固定顺序排列主唱，用「A＆B」「A＆C」「A＆B＆C」自动跟随各自的颜色。
通用名「和声」用 `colors` 指定色带。正文和振假名待唱用白色填充、角色色描边，唱到后交换填充与描边。
用细深色外边隔开亮背景。选用角色服装或饰品的颜色并适当降低饱和度，避免把多人混成单一平均色。
把相近色排在一起，例如珊瑚粉 `#C56369`、藤紫 `#7461AE`、海青 `#277F84`。二重唱只保留参与者的色带。

用 `KM previews <job> --only singers` 核对每个组合，再用 `KM frame <job> <秒>` 对照亮暗场、独唱转合唱、同一行走字前后。
用 `fx_particle_count` 和 `fx_particle_size_em` 调节星点，用 `scanline_width_px` 调节扫光宽度。若另交 ASS，检查 `\2c` 待唱白字、`\3c` 分唱描边和 `\1c` 已唱色。白边应随擦色推进，行首色点只作辅助。

### 现场分唱复核

1. 先查同场或同一录音的分唱稿，再核对官方歌词。原版独唱、现场对唱可能共用歌词。保留现场加唱、清唱、采样与实际发音，标出不确定的采样归属。
2. 沿着分离人声逐句听，遇到应答时连同前后句一起听。用已确认的独唱片段作音色参照，必要时对照左右声道、原混音、重复段落和时频图。镜头、音量和单次音色匹配都不足以证明换人。不要把混响、同人叠录或音量起伏拆成分唱。
3. 区分整句合唱、句内接唱和异词应答。接唱核对到字，检查句尾何处合唱。同一人跨句延音要与下句的主唱走字分开。独立应答保留主唱的释放点，括号内另设时间轴及应答者配色。检查最后一个演唱字的释放时间，避免无时间戳的右括号让整行提前消失。逐项解释 QA 报出的重叠。
4. 用户确认的分工按时间段与文本记录。相似的下一段也要复听，不能直接套用。验收时只请用户判断仍不确定的部分，已确认项可作为对照。
5. 报幕或原片文字占据下方时，两行字幕连同待唱预告一起置顶。选择短句间隙整组回到底部。检查切换前、切换时、切换后三帧，包含淡出尾帧。

使用 `KM studio JOB --catalog` 查看本机引擎提供的选项。模板 `link_v5` 沿用上游蓝粉教科书体，效果可选 `guiding_star`、`pudding`、`moonbeam` 等。
通过 `KM style JOB @style.json` 设置独立应答角色的相对字号与特效。下例的 `answer` 须替换成工程里给应答单独分配的角色 ID，避免连主唱一起缩小。主唱和应答可用同一个人的颜色。

```json
{"singer_tints":true,"singer_styles":{"answer":{"color":"#277F84","size_pct":76,"role_effects":{"sing":"pudding_sing","pudding_strength_pct":55}}}}
```

复核页用 Skia 生成待唱、唱完两套字图，浏览器按字轴和注音时钟擦色。动态背景带、叠加轨和粒子请用引擎帧与实渲片段检查。

### 封面选帧

正式视频导出附带封面，原唱与伴奏共用一张。试看、区间导出和仅导出字幕工程时跳过。
优先选人物清晰的近景，检查多人是否同框。自动选帧只评估对比度与细节，需复核脸部和动作。
选帧参数写入 JSON 文件，执行 `KM set <job> --options @cover.json` 后运行
`KM export <job> --kinds cover`。单改封面不会使视频母版过期。

```json
{"cover":{"time":30,"title":"歌名","align":"center","zoom":1.2,"x":0.5,"y":0.18,"export_4_3":false}}
```

`time` 是项目画面秒数，省略时自动抽选。标题默认取歌名，可缩短，位置选 `left / center / right`。
双语封面另设 `subtitle` 放译名。译名在原名下方单独排版，不需要译名时省略该字段。
英文原名通常只保留一行。用原片双人近景与同曲报幕作两张参考图合成时，核对人脸、手势、字母大小写与连字符。将图片保存在工程内并写入 `{"cover":{"image":"drafts/cover_art.png","title":"","subtitle":"","export_4_3":false}}`，避免重复加标题。记录取帧位置和生成方式，复查缩略图、居中裁切与验收页的封面。
`zoom` 从 1 开始，放大后用 0 到 1 的 `x`、`y` 调整裁切，0 靠左或靠上，1 靠右或靠下。
有现成构图或另行生成的原图时，设 `cover.image` 为文件路径。已经配字的图设置 `title` 为空字符串。
标题排在 16:9 画面的中央 4:3 安全区内。选帧时把人脸与关键动作也放在这个区域。
`export_4_3` 开启时另存 1440×1080 的居中裁切版，两份图共用一次取帧与排字。
只允许上传一张图时使用 16:9 版。用户明确不要封面时用 `{"cover":false}`。

### Style overrides

Useful `overrides` (any `krok_helper.subtitle_render.domain.models.Style` field is accepted; values
are at 1080p and rescaled to the output height):

| field | meaning |
|---|---|
| `font_family`, `font_weight`, `font_size_px`, `letter_spacing_px` | main text font |
| `stroke_width_px`, `stroke2_enabled`, `stroke2_width_px` | outline / second outline |
| `decoration_kind` (`none`/`shadow`/`glow`), `glow_radius_px`, `glow_concentration_level` | decoration |
| `ruby_font_size_px`, `ruby_gap_px` | furigana size / distance |
| `line_y_position` (`bottom`/`center`/`top`), `line_y_margin_px`, `line_gap_px`, `horizontal_margin_px` | layout |
| `line_lead_in_ms` (default 1800), `line_tail_ms` (1000) | how early lines appear / linger |
| `entry_anim`, `exit_anim`, `karaoke_anim`, `sing_fx` | per-song effects (see `effects` above) |
| `vertical` | vertical (縦書き) layout |

English lyrics: `{"ruby": false, "overrides": {"font_family_latin": "Segoe UI", "space_width_percent": 28,
"font_size_px": 88}}` (serif: `Georgia`); `font_family_latin` draws Latin letters / digits, the
template font keeps any kana / kanji.

Colours per state live in the template; for a one-off colour change prefer switching template or
`singer_styles`. `cast_delay_ms` (投屏延迟, default 200) is an export option; `fps` is 24 / 25 / 30 /
50 / 60 / 120, or `"source"` to follow the material's own frame rate.

`background` is a type plus a few options. Three modes cover everything:

| `type` | fields | for |
|---|---|---|
| `video` | `path` (absolute or job-relative; the job's own video is `source`), `offset` (start N s in) | the material's video, a web MV, any local video |
| `montage` | the 混剪 design (below); `mv` / `spectrum` are older names of the same design | images / video clips cut to the beat |
| `oped` | `segments` (see SKILL.md "OP/ED 拼接背景") | long takes / official PVs stitched |

`subs` (`color`) is the subtitles-on-a-plain-colour utility (green `#00B140` for keying), not one of
the modes; `color` and `image` (`path` relative to the job, e.g. an upload) are plain fills.

**乐曲可视化 is one switch on top of any of them** (`visualize`): on a design it keeps the design's
own visualiser layers — `false` drops them at load time without touching the saved spec; on a video /
OPED / image background it is composited on as one extra layer (rendered once on black,
screen-blended, cached per song). `visualize_mode` picks the treatment: `auto` (default — the
material's resolution / frame rate decide) · `overlay` 直接叠加 · `dim` 背景变淡 · `blur` 毛玻璃
(only the area the visualiser covers is frosted — the overlay doubles as the mask, so a ring-shaped
patch gets a ring-shaped glass).

That overlay is an ordinary spec, not a fixed band — design it per song: any of the layer types
below (`spectrum` / `waveform` / `pulse` / `particles` …), any position, size and shape (bottom band,
ring around a face, scattered patches). `KM mv <job> --overlay @spec.json` writes
`render/overlay_spec.json`, `KM mv <job> --overlay` prints it, and the same `palette` / `$0..$4` /
`react` rules as a design apply; without the file a default bottom band is used.

## QA flags (`KM qa`)

| note | meaning | usual fix |
|---|---|---|
| 没有时间戳 | line not aligned (e.g. after `set_ruby`) | `realign` |
| 人声能量很低，疑似错位 | line sits in silence | `realign` (maybe `--window` from `match` estimates) |
| 与语音识别位置相差 ±X 秒 | disagrees with ASR; ASR can be ±1 s off — check the synced reference | realign if > 2.5 s |
| 语速过快 | line squeezed into too little time | realign with neighbours |
| 行持续偏长 | slow line; fine for ballads | listen |
| 第 k 字…持续 X 秒，其中 Y% 无人声 | breath inside a syllable | `set_pause` / realign |
| 与下一行重叠 | end overlaps next start | `set_line_end` or realign both |
| N 个字时长不足 45ms | squeezed syllables | realign |

## 混剪 / 可视化 design

Two designs per job — the visualisation design (`render/mv_spec.json`: cover / MV art plus the
spectrum-style visualisers, for a song without footage) and the montage design
(`render/montage_spec.json`: images and / or video clips cut to the beat). A spec with a `montage`
layer is saved as the montage design; saving a design (also `mv_preset`) updates the one the job
currently uses. Write one with `KM mv <job> --spec @spec.json` (`--kind` to force), print it with
`KM mv <job> --show [--kind montage]`. A spec with only `"preset"` (+ `theme`/`notes`/`palette`) is
completed from that preset. Without `fps` the background renders at the output frame rate; the
乐曲可视化 switch over the design is described above.

```json
{"preset": "starry_prayer", "theme": "祈愿 · 星空 · 生命", "notes": "歌词围绕祈祷与生命……",
 "palette": "auto", "fps": 30, "seed": 7,
 "layers": [{"type": "gradient", "stops": [[0, "$0"], [1, "$1"]]}, {"type": "stars", "count": 220}]}
```

Rules: layers draw bottom → top. Colours are hex or palette refs `"$0".."$4"` (`"auto"` derives
the palette from the cover: dark → light accents). Positions / sizes are fractions of the frame
(`x` of width, `y`/sizes of height). Any layer can react to the music with `"react": "bass" |
"mid" | "high" | "energy" | "onset" | "flux"` and strength `"k"`. `"optional": true` drops a
cover-based layer when there is no cover. Keep the lower ~35 % calm for the karaoke lines (dark
ground, a `lyrics_band`), put busy motifs above. Presets (`--list-presets`): `starry_prayer` 星空祈愿,
`sakura_spring` 樱花, `rainy_night` 雨夜, `neon_city` 霓虹都市, `ocean_summer` 海边夏日, `winter_snow`
冬雪, `sunset_nostalgia` 夕阳怀旧, `cosmic_battle` 宇宙战歌, `anime_montage` 动画 / 游戏混剪,
`spectrum_classic` 经典频谱; montage presets `anime_montage` 标准混剪, `montage_cinematic` 电影感混剪,
`montage_beat` 高燃踩点混剪, `game_montage` 游戏素材卡点混剪 (video clips: hard cuts on the beat).

| layer `type` | key fields |
|---|---|
| `gradient` | `stops [[pos, colour]…]` vertical sky / base |
| `cover_bg` | blurred cover fill: `blur`, `dim` |
| `nebula` | soft colour clouds: `colors`, `react` |
| `stars` | `count`, `y1` (lowest star), `twinkle`, `color` |
| `aurora` | `colors`, `y`, `amp` |
| `moon` / `sun` | `x`, `y`, `r`, `color`, `color2`, `glow`, `stripes` (sun, retro) |
| `clouds` | `count`, `y0`, `y1`, `color`, `alpha` (drifting) |
| `light_rays` | `x`, `y`, `count`, `color` (god rays, react recommended) |
| `silhouette` | `shape`: `hills` / `mountains` (`snow`) / `city` (`windows` colour) / `tree` (`x`, `size`) / `waves`; `y`, `color`, `layers` |
| `grid` | retro perspective floor: `horizon`, `color`, `speed` |
| `image` | `src` (`"cover"` or a file path), `shape` `circle` / `rounded`, `x`, `y`, `size`, `spin` (deg/s), `ring` colour |
| `montage` | beat-synced montage of the pool: images from `mv-assets`, video clips from `mv-clips` (below) |
| `spectrum` | `style` `bars` / `mirror` / `ring` (`x`, `y`, `radius`) / `horizon` / `wave`; `x0`, `x1`, `y`, `height`, `bands`, `colors`, `alpha` |
| `waveform` | oscilloscope line: `x0`, `x1`, `y`, `height`, `color`, `alpha` |
| `pulse` | radial glow on the beat: `x`, `y`, `r`, `color`, `react` |
| `flash` | full-frame flash on hits: `color`, `react: "onset"`, `k` |
| `particles` | `kind` `rain` / `petals` / `sparkles` / `fireflies` / `snow` / `bokeh` / `embers` / `dust` / `bubbles`; `count`, `color`, `y0`, `y1` |
| `lyrics_band` | darkening band for the lyrics: `from` (y), `alpha` |
| `letterbox` | cinema bars top and bottom: `size`, `color` |
| `vignette` (`strength`), `grain` (`amount`), `scanlines` (`alpha`) | finishing |
| `progress` | thin progress bar: `color` |
| `title` | `text` / `sub` (`{title}`, `{artist}`), `show [t0, t1]`, `y`, `size`, `font`, `color` |

### Montage layer

```json
{"type": "montage", "bars": 2, "min_shot": 1.5, "max_shot": 10, "transitions": "auto",
 "trans": 0.5, "dim": 0.08, "fit": "cover",
 "exclude": ["a1b2c3"], "pins": [{"t": 92.5, "asset": "d4e5f6"}]}
```

| field | meaning |
|---|---|
| `bars` | bars per shot at normal energy (halved when loud, doubled when quiet); raised automatically when the pool is too small |
| `min_shot`, `max_shot` | shot length limits (s) |
| `transitions` | `auto` (default, smooth: a crossfade at every cut, longer at section starts and in quiet parts) · `beat` (energetic: snap zoom at section starts, white flash on strong hits, hard cuts) · or one of `cut` / `crossfade` / `zoom` / `flash`; `trans` = crossfade seconds |
| `punch` | zoom kick on every onset, default 0 — on still images it looks like twitching, so only for explicitly "燃" edits and only when the user wants it |
| `dim` | darken the images so lyrics stay readable |
| `fit` | `cover` (crop to fill) or `contain` (whole image on a blurred copy; used automatically for very tall / wide images) |
| `prefer` | origin priority when the pool has more images than needed, default `["user", "web", "video"]` (the user's packs first); `"even"` = proportional. Chosen images are interleaved by origin |
| `exclude`, `images` | skip these asset ids / use only these, in this order |
| `pins` | force an image onto a moment (a character's solo line, the title drop) |
| `beat_cuts` | `true`: in loud parts shots may end on any beat, not only on bar starts (faster 卡点) |
| `avoid` | clip / image ids to use last (`mv-clips --avoid-from <project>` fills it with another song's shots) |
| | planner: clips from one source play in source order (a backwards jump only happens when nothing else can fill the shot); pins / section tags / a strong motion fit can overrule it |
| `sources` | ingredient types of the montage: `["image", "clip"]` (default, freely mixed) · `["image"]` images only · `["clip"]` video clips only |
| `section_pace` | per-section shot-length multiplier — defaults differ by ingredient: video clips `{"chorus": 0.75, "verse": 1.5, "instrumental": 3.0}` (a calm interlude may hold one long clip shot, up to 20 s), images `{"chorus": 0.5, "verse": 1.0, "instrumental": 1.25}` (stills never linger too long). Sections: a repeated passage and its source = chorus, other sung blocks = verse, sung gaps / intro / outro = instrumental; the hottest sung block counts as chorus even without repeated lyrics |
| `section_motion` | per-section clip-motion preference, e.g. `{"chorus": "high", "instrumental": "low"}` (default): the chorus takes the most dynamic clips, quiet passages the calmest |
| `section_tags` | per-section tag affinity for images and clips, e.g. `{"chorus": ["battle", "concert"], "instrumental": ["calm"]}` — shots whose tags match the section are preferred |
| `lyric_tags` | tag windows by lyric content, `[{"t0": s, "t1": s, "tags": ["desert","calm"]}]` — the agent reads the lyrics and tags the passages; shots with matching content tags are preferred there. Clips carry derived tags (`dynamic`/`calm`/`bright`/`dark`) from the scan; add semantic ones during review with `mv-clips --tag "#3=concert"` / `mv-assets --tag` |
| `images` | explicit use order laid out by the agent (`mv-clips --list` → judge → id list): the planner plays them in that order (length-fit / source-order guards still apply) |
| `clip_zoom` | slow push-in on video clips over a shot (e.g. 0.04); images keep their Ken Burns move |
| `cut_energy` | clips: hard cut only where the music's energy is at least this (default 0.4), crossfade below — raise it (0.6) for a gentle song so only the loudest choruses cut hard |
| `max_scale` | how far a small pool may lengthen the shots (default 4.0); 1.0 keeps the designed pacing and repeats the least-used clips instead (better for 卡点 than slowing short clips down) |
| `prefer_tags` | clips carrying one of these tags (`mv-clips --tag`, e.g. `["concert","noa"]`) are chosen first; `best`-tagged clips always get a bonus |

Every image shot gets a slow, deterministic Ken Burns move. Pool entries carry `origin` (`user` image
pack / `web` / `video` scene / `clip` = video clip) and the original file `name`. Clip entries
(`kind: "clip"`) point into the footage library (`src`, `t_in`, `t_out`, `crop`) and carry `motion`
/ `score`; the planner gives a clip shot `in` (seconds into the clip) and `speed` (< 1 = slowed
because the clip is shorter than the shot). With `transitions: "auto"` a clip shot is a hard cut on
the beat, or a short crossfade where the music is quiet. `render/montage_plan.json` has the full
plan (each shot: `t0`, `t1`, `asset`, `why` = `new` / `repeat` / `pin` / `fallback`), `KM mv-assets
<job> --plan` the summary. Image sourcing rules are in SKILL.md (ask before downloading, record
`--source` / `--credit`).
