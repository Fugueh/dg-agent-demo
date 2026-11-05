/* 极简 Markdown 渲染（离线可用，不引第三方库）。
   先整体 HTML 转义，再按块解析，所以模型输出里的任何 HTML 都不会被执行。
   支持：段落、# 标题、- / 1. 列表、> 引用、``` 代码块、| 表格 |、--- 分隔线，
   行内 **粗体** *斜体* `代码`。 */
"use strict";

(function () {
  const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

  function inline(s) {
    // s 已转义。先抽出行内代码，避免其中的 * 被当成强调
    const codes = [];
    s = s.replace(/`([^`]+)`/g, (_, c) => `\u0000${codes.push(c) - 1}\u0000`);
    s = s.replace(/\*\*(?=\S)(.+?)(?<=\S)\*\*/g, "<strong>$1</strong>")
         .replace(/__(?=\S)(.+?)(?<=\S)__/g, "<strong>$1</strong>")
         .replace(/(^|[^*])\*(?=[^\s*])([^*]+?)(?<=\S)\*(?!\*)/g, "$1<em>$2</em>");
    return s.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${codes[+i]}</code>`);
  }

  const isTableSep = (l) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l);
  const cells = (l) => l.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => inline(c.trim()));

  function render(md) {
    const lines = esc(String(md ?? "")).replace(/\r\n?/g, "\n").split("\n");
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const l = lines[i];
      if (/^\s*$/.test(l)) { i++; continue; }

      if (/^\s*```/.test(l)) {                                   // 代码块（未闭合时吃到结尾，适配流式输出）
        const buf = [];
        i++;
        while (i < lines.length && !/^\s*```/.test(lines[i])) buf.push(lines[i++]);
        i++;
        out.push(`<pre><code>${buf.join("\n")}</code></pre>`);
        continue;
      }
      let m;
      if ((m = l.match(/^\s*(#{1,6})\s+(.*)$/))) {               // 标题：对话气泡里统一降到 h4–h6
        const lv = Math.min(6, m[1].length + 3);
        out.push(`<h${lv}>${inline(m[2])}</h${lv}>`);
        i++; continue;
      }
      if (/^\s*([-*_])\s*(\1\s*){2,}$/.test(l)) { out.push("<hr>"); i++; continue; }

      if (/\|/.test(l) && i + 1 < lines.length && isTableSep(lines[i + 1])) {   // 表格
        const head = cells(l);
        i += 2;
        const rows = [];
        while (i < lines.length && /\|/.test(lines[i]) && !/^\s*$/.test(lines[i])) rows.push(cells(lines[i++]));
        out.push(`<table><thead><tr>${head.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>` +
          rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("") + "</tbody></table>");
        continue;
      }
      if (/^\s*&gt;\s?/.test(l)) {                                // 引用
        const buf = [];
        while (i < lines.length && /^\s*&gt;\s?/.test(lines[i])) buf.push(lines[i++].replace(/^\s*&gt;\s?/, ""));
        out.push(`<blockquote>${inline(buf.join("<br>"))}</blockquote>`);
        continue;
      }
      const ul = /^\s*[-*+]\s+/, ol = /^\s*\d+[.)]\s+/;
      if (ul.test(l) || ol.test(l)) {                             // 列表（一级；缩进的子项并入上一项）
        const tag = ol.test(l) ? "ol" : "ul", re = tag === "ol" ? ol : ul;
        const items = [];
        while (i < lines.length && (re.test(lines[i]) || (items.length && /^\s{2,}\S/.test(lines[i])))) {
          if (re.test(lines[i])) items.push(lines[i].replace(re, ""));
          else items[items.length - 1] += "<br>" + lines[i].trim();
          i++;
        }
        out.push(`<${tag}>${items.map((t) => `<li>${inline(t)}</li>`).join("")}</${tag}>`);
        continue;
      }
      const buf = [];                                             // 段落：连续非空行，换行保留
      while (i < lines.length && !/^\s*$/.test(lines[i]) && !/^\s*(```|#{1,6}\s|[-*+]\s|\d+[.)]\s|&gt;)/.test(lines[i])
             && !(/\|/.test(lines[i]) && i + 1 < lines.length && isTableSep(lines[i + 1]))) buf.push(lines[i++]);
      if (!buf.length) buf.push(lines[i++]);
      out.push(`<p>${inline(buf.join("<br>"))}</p>`);
    }
    return out.join("");
  }

  window.renderMarkdown = render;
})();
