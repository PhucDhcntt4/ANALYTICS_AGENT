const INLINE_PATTERN =
  /(`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|\[[^\]\n]+\]\(https?:\/\/[^\s)]+\)|\*[^*\n]+\*|_[^_\n]+_)/g;

function appendInline(container, value) {
  const text = String(value ?? "");
  let cursor = 0;

  for (const match of text.matchAll(INLINE_PATTERN)) {
    const token = match[0];
    const index = match.index ?? 0;
    if (index > cursor) {
      container.append(document.createTextNode(text.slice(cursor, index)));
    }

    if (token.startsWith("`")) {
      const code = document.createElement("code");
      code.textContent = token.slice(1, -1);
      container.append(code);
    } else if (token.startsWith("**") || token.startsWith("__")) {
      const strong = document.createElement("strong");
      strong.textContent = token.slice(2, -2);
      container.append(strong);
    } else if (token.startsWith("[")) {
      const parts = token.match(/^\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)$/);
      if (parts) {
        const link = document.createElement("a");
        link.textContent = parts[1];
        link.href = parts[2];
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        container.append(link);
      } else {
        container.append(document.createTextNode(token));
      }
    } else {
      const emphasis = document.createElement("em");
      emphasis.textContent = token.slice(1, -1);
      container.append(emphasis);
    }

    cursor = index + token.length;
  }

  if (cursor < text.length) {
    container.append(document.createTextNode(text.slice(cursor)));
  }
}

function isTableSeparator(line) {
  const cells = line.trim().replace(/^\||\|$/g, "").split("|");
  return (
    cells.length > 1 &&
    cells.every((cell) => /^\s*:?-{3,}:?\s*$/.test(cell))
  );
}

function tableCells(line) {
  return line
    .trim()
    .replace(/^\||\|$/g, "")
    .split("|")
    .map((cell) => cell.trim());
}

function appendTable(container, lines, start) {
  const wrapper = document.createElement("div");
  wrapper.className = "markdown-table-scroll";
  const table = document.createElement("table");
  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");

  for (const value of tableCells(lines[start])) {
    const th = document.createElement("th");
    appendInline(th, value);
    headRow.append(th);
  }
  thead.append(headRow);

  const tbody = document.createElement("tbody");
  let index = start + 2;
  while (index < lines.length && lines[index].includes("|")) {
    const row = document.createElement("tr");
    for (const value of tableCells(lines[index])) {
      const td = document.createElement("td");
      appendInline(td, value);
      row.append(td);
    }
    tbody.append(row);
    index += 1;
  }

  table.append(thead, tbody);
  wrapper.append(table);
  container.append(wrapper);
  return index;
}

function appendCodeBlock(container, language, codeText) {
  const wrapper = document.createElement("section");
  wrapper.className = "markdown-code-block";

  const header = document.createElement("div");
  header.className = "markdown-code-header";
  const label = document.createElement("span");
  label.textContent = language || "code";
  const copy = document.createElement("button");
  copy.type = "button";
  copy.textContent = "Sao chép";
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(codeText);
      copy.textContent = "Đã sao chép";
      setTimeout(() => {
        copy.textContent = "Sao chép";
      }, 1600);
    } catch {
      copy.textContent = "Không thể sao chép";
    }
  });
  header.append(label, copy);

  const pre = document.createElement("pre");
  const code = document.createElement("code");
  code.textContent = codeText;
  pre.append(code);
  wrapper.append(header, pre);
  container.append(wrapper);
}

function startsBlock(lines, index) {
  const line = lines[index] ?? "";
  return (
    !line.trim() ||
    /^```/.test(line.trim()) ||
    /^#{1,4}\s+/.test(line) ||
    /^\s*[-*+]\s+/.test(line) ||
    /^\s*\d+[.)]\s+/.test(line) ||
    /^>\s?/.test(line) ||
    /^\s*(---+|___+|\*\*\*+)\s*$/.test(line) ||
    (line.includes("|") && isTableSeparator(lines[index + 1] ?? ""))
  );
}

export function renderMarkdown(container, source) {
  const lines = String(source ?? "").replace(/\r\n?/g, "\n").split("\n");
  let index = 0;

  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) {
      index += 1;
      continue;
    }

    const fence = line.trim().match(/^```([\w#+.-]*)\s*$/);
    if (fence) {
      const codeLines = [];
      index += 1;
      while (index < lines.length && !/^```\s*$/.test(lines[index].trim())) {
        codeLines.push(lines[index]);
        index += 1;
      }
      appendCodeBlock(container, fence[1], codeLines.join("\n"));
      index += index < lines.length ? 1 : 0;
      continue;
    }

    const heading = line.match(/^(#{1,4})\s+(.+)$/);
    if (heading) {
      const element = document.createElement(`h${Math.min(heading[1].length + 1, 5)}`);
      appendInline(element, heading[2]);
      container.append(element);
      index += 1;
      continue;
    }

    if (line.includes("|") && isTableSeparator(lines[index + 1] ?? "")) {
      index = appendTable(container, lines, index);
      continue;
    }

    const unordered = /^\s*[-*+]\s+(.+)$/.exec(line);
    const ordered = /^\s*\d+[.)]\s+(.+)$/.exec(line);
    if (unordered || ordered) {
      const list = document.createElement(unordered ? "ul" : "ol");
      const pattern = unordered ? /^\s*[-*+]\s+(.+)$/ : /^\s*\d+[.)]\s+(.+)$/;
      while (index < lines.length) {
        const itemMatch = pattern.exec(lines[index]);
        if (!itemMatch) break;
        const item = document.createElement("li");
        appendInline(item, itemMatch[1]);
        list.append(item);
        index += 1;
      }
      container.append(list);
      continue;
    }

    if (/^>\s?/.test(line)) {
      const quote = document.createElement("blockquote");
      const values = [];
      while (index < lines.length && /^>\s?/.test(lines[index])) {
        values.push(lines[index].replace(/^>\s?/, ""));
        index += 1;
      }
      appendInline(quote, values.join(" "));
      container.append(quote);
      continue;
    }

    if (/^\s*(---+|___+|\*\*\*+)\s*$/.test(line)) {
      container.append(document.createElement("hr"));
      index += 1;
      continue;
    }

    const paragraphLines = [line.trim()];
    index += 1;
    while (index < lines.length && !startsBlock(lines, index)) {
      paragraphLines.push(lines[index].trim());
      index += 1;
    }
    const paragraph = document.createElement("p");
    appendInline(paragraph, paragraphLines.join(" "));
    container.append(paragraph);
  }
}
