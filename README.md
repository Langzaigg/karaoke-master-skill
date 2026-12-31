# Karaoke Master

把 MV 或音频交给 Agent，就能拿到带逐字走色的卡拉 OK 视频。默认先做完，再把值得复听的几处标给你。想自己调，也可以随时进工作台。

<img src="images/kaguya-reply-live.jpg" width="100%" alt="Reply 现场片段，辉夜的主唱用珊瑚粉，彩叶的括号应答用海青色独立走字">

## 试试这样说

> 把这个 MV 做成 KTV，跟随原片画质，日文加振假名，给我原唱和伴奏两版。

> 这首是双人现场版。两个人用不同颜色，合唱拼色，句尾应答单独走字。

## 做完怎么改

**在验收页复听。** 点时间从前两秒开始播放，随时切换原唱和伴奏。标记「通过」或「需调整」，写下想改的地方，复制反馈给 Agent。

**进工作台精调。** 点「进入工作台微调」回到对应位置，拖动时间轴、改注音或给一句里的不同字分配歌手。也可以一开始就说「打开工作台，我想先选字幕样式」。工程会保留 `.sug` 和 `.yurika`，方便以后接着改。

<img src="images/kaguya-duet.jpg" width="49%" alt="Reply 双人合唱的上下拼色"> <img src="images/kaguya-title.jpg" width="49%" alt="Ex-Otogibanashi 片头报幕期间两行字幕一起置顶">

## 开始使用

```bash
git clone https://github.com/Langzaigg/karaoke-master-skill.git
```

将 [skills/karaoke-master](skills/karaoke-master) 链接或复制到 Agent 的技能目录。准备好 Python、Git 和 FFmpeg，第一次使用时让 Agent 按 [SKILL.md](skills/karaoke-master/SKILL.md) 检查并配置环境。

需要显卡加速时，让 Agent 检查本机对 CUDA、ROCm 等后端的支持，选合适的路线并用短片验证。

基于 [Lin-K Lyrics](https://github.com/karaoke-studio/karaoke-studio) 和 [StrangeUtaGame](https://github.com/karaoke-studio/StrangeUtaGame) · [作者](AUTHORS.md) · [来源声明](NOTICE) · [GPL v3](LICENSE)

图例取自《超かぐや姫！》ツクヨミ感謝祭，素材权利归原权利人。默认日文对齐模型 [NextFire](https://huggingface.co/NextFire/mms-300m-ForcedAligner-karaoke-ja-Latn) 限非商业用途。
