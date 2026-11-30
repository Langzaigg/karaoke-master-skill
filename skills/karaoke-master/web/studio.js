/* One form shared by the material and review pages. The selected layout is
   copied into the job, so older projects also work on another installation. */
let studioCatalog;
async function showStudio(host, job) {
  if (!host) return;
  const opts = job.options || {};
  const saved = opts.studio || {};
  const signature = JSON.stringify([saved, opts.effect, opts.align_model, opts.asr_model, job.previews?.studio_sample, job.render?.backend_status]);
  if (host.dataset.signature === signature || host.contains(document.activeElement)) return;
  host.dataset.signature = signature;
  try {
    const catalog = await (studioCatalog ||= api("/api/studio"));
    if (host.dataset.signature !== signature) return;
    const form = document.createElement("form");
    form.className = "studio-grid";
    const fields = {};
    function field(key, label, values, value, type = "text") {
      const wrapper = document.createElement("label");
      wrapper.textContent = label;
      const input = document.createElement(values ? "select" : "input");
      if (values) for (const [id, title] of Object.entries(values)) input.add(new Option(title, id));
      else input.type = type;
      if (type === "checkbox") input.checked = Boolean(value);
      else input.value = value ?? "";
      wrapper.append(input);
      form.append(wrapper);
      fields[key] = input;
    }
    const optional = (items) => ({"": "无", ...items});
    field("backend", "字幕后端", {qt: "Qt Painter", skia: "Skia"}, saved.backend || "qt");
    field("effect", "字幕特效", catalog.effects, opts.effect || "classic");
    field("band", "行背景带", optional(catalog.bands), saved.band);
    field("static_notes", "五线谱两端音符", null, saved.static_notes ?? true, "checkbox");
    field("dynamic_notes", "五线谱动态音符", null, saved.dynamic_notes ?? true, "checkbox");
    field("material", "唱过的文字材质", optional(catalog.materials), saved.material);
    field("filter", "文字后期滤镜", optional(catalog.filters), saved.filter);
    field("material_speed", "材质流速（%）", null, saved.material_speed ?? 40, "number");
    field("material_scale", "材质纹理比例（%）", null, saved.material_scale ?? 100, "number");
    field("feather", "走字羽化（0–120 px）", null, saved.feather ?? 0, "number");
    field("blend", "扫字线混合", {normal:"正常",screen:"滤色",add:"相加"}, saved.blend || "normal");
    field("decoration", "文字装饰", {"":"跟随模板",shadow:"阴影",glow:"发光",both:"阴影和发光"}, saved.decoration);
    field("shadow_blur", "阴影柔化（px）", null, saved.shadow_blur ?? 0, "number");
    field("scanline", "扫字线形态", optional({band:"高亮带",flame:"烈焰棒",bubble:"水泡",image:"自定义图片"}), saved.scanline);
    field("scanline_image", "扫字线图片路径", null, saved.scanline_image);
    field("romaji", "下层罗马音", null, saved.romaji, "checkbox");
    field("countdown", "BPM 导唱灯", null, saved.countdown, "checkbox");
    field("bpm", "BPM（可填 auto 自动检测）", null, saved.bpm ?? "120");
    field("bpm_scale", "拍速", {"0.5":"半速","1":"原速","2":"倍速"}, saved.bpm_scale || 1);
    field("lamp_count", "导唱灯数量", null, saved.lamp_count || 4, "number");
    field("layout", "布局预设", {"":"工程原布局", ...catalog.layouts}, saved.layout);
    field("save_layout", "将当前布局另存为", null, "");
    field("tpl", "N3 字体模板路径（.tpl）", null, saved.tpl);
    field("kra", "KRA 字幕源路径", null, saved.kra);
    field("kra_mode", "KRA 用途", {overlay:"叠加字幕轨",primary:"作为主字幕"}, saved.kra_mode || "overlay");
    field("group", "KRA 时间回退", {single:"保留单轨",split:"按段分轨"}, saved.group || "single");
    field("asr_model", "ASR 模型", null, opts.asr_model || job.analysis?.asr_model || "large-v3-turbo");
    field("align_model", "SUG 对齐模型或目录", null, opts.align_model || "NextFire/mms-300m-ForcedAligner-karaoke-ja-Latn");
    const apply = document.createElement("button");
    apply.className = "btn primary"; apply.textContent = "应用设置"; apply.type = "submit";
    form.append(apply);
    const status = document.createElement("span");
    status.textContent = job.render?.backend_status || "";
    form.append(status);
    form.onsubmit = async (event) => {
      event.preventDefault();
      const patch = Object.fromEntries(Object.entries(fields).map(([key, input]) =>
        [key, input.type === "checkbox" ? input.checked : input.value.trim()]));
      if (!patch.save_layout) delete patch.save_layout;
      if (patch.material || patch.filter || Number(patch.feather) || Number(patch.shadow_blur) || patch.decoration === "both" || patch.blend !== "normal") patch.backend = "skia";
      try {
        await act("studio", patch);
        if (patch.save_layout) studioCatalog = null;
        if (S.d1) S.d1.options.effect = patch.effect;
        apply.blur();
        toast("已提交字幕设置");
      } catch (error) { toast(error.message); }
    };
    host.replaceChildren(form);
    if (job.previews?.studio_sample) {
      const img = document.createElement("img");
      img.alt = "当前字幕设置的引擎样片";
      img.src = fileUrl(job.previews.studio_sample.path) + "?v=" + job.previews.studio_sample.rev;
      img.style.maxWidth = "100%";
      host.append(img);
    }
  } catch (error) {
    studioCatalog = null;
    host.textContent = "读取字幕设置失败：" + error.message;
    delete host.dataset.signature;
  }
}
