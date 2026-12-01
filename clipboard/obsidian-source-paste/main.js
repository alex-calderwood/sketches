/**
 * Source Paste — preserve backlinks when pasting into Obsidian.
 *
 * Chrome tags every copy with a private pasteboard flavor,
 * `org.chromium.source-url`, holding the URL of the page the copy came
 * from. No paste target reads it — but Electron's clipboard module passes
 * format strings straight through as NSPasteboard types on macOS, so an
 * Obsidian plugin can. This plugin intercepts paste, converts the clipboard
 * HTML to markdown the same way Obsidian would (htmlToMarkdown), and
 * appends a citation rendered from a template.
 *
 * No build step: plain CommonJS, loaded directly by Obsidian.
 */

const {
  Plugin,
  PluginSettingTab,
  Setting,
  Notice,
  htmlToMarkdown,
} = require("obsidian");

// Citation styles. "dropdown" is a foldable callout — Obsidian renders
// `> [!quote]-` as a collapsed block with a toggle arrow; the title line
// shows a clickable host link, expanding reveals the full URL.
const TEMPLATE_PRESETS = {
  // Custom [!source] type, de-boxed by the plugin's styles.css into a
  // bare muted line — collapsed by default, Notion-toggle style.
  minimal: "\n\n> [!source]- source: {host}\n> {url}",
  dropdown: "\n\n> [!quote]- source: [{host}]({url})\n> {url}",
  line: "\n\n> source: [{host}]({url})",
  dataview: "\n\nsource:: {url}",
};

const DEFAULT_SETTINGS = {
  // Rewrite every ⌘V that carries a source URL. When off, only the
  // "Paste with source link" command appends the citation.
  autoAppend: true,
  style: "minimal",
  // Placeholders: {url} {host} {date}
  template: TEMPLATE_PRESETS.minimal,
  // Don't append when the copied text is just the URL itself
  // (e.g. copying from the address bar).
  skipBareUrls: true,
};

/** Read Chrome's source-url flavor off the system clipboard, if present. */
function readSourceUrl() {
  try {
    const { clipboard } = require("electron");
    const buf = clipboard.readBuffer("org.chromium.source-url");
    if (buf && buf.length > 0) {
      const url = buf.toString("utf8").trim();
      if (/^https?:\/\//.test(url)) return url;
    }
  } catch (err) {
    // Not desktop, or Electron refused the format — behave as if absent.
    console.debug("source-paste: readBuffer failed", err);
  }
  return null;
}

function renderCitation(template, url) {
  let host = url;
  try {
    host = new URL(url).hostname.replace(/^www\./, "");
  } catch (_) {}
  // Parens in a URL break markdown link syntax.
  const safeUrl = url.replace(/\(/g, "%28").replace(/\)/g, "%29");
  const date = new Date().toISOString().slice(0, 10);
  return template
    .replace(/\{url\}/g, safeUrl)
    .replace(/\{host\}/g, host)
    .replace(/\{date\}/g, date)
    .replace(/\\n/g, "\n");
}

class SourcePastePlugin extends Plugin {
  async onload() {
    this.settings = Object.assign({}, DEFAULT_SETTINGS, await this.loadData());
    this.addSettingTab(new SourcePasteSettingTab(this.app, this));

    this.registerEvent(
      this.app.workspace.on("editor-paste", (evt, editor) => {
        if (!this.settings.autoAppend) return;
        if (evt.defaultPrevented) return;

        const url = readSourceUrl();
        if (!url) return;

        const html = evt.clipboardData.getData("text/html");
        const text = evt.clipboardData.getData("text/plain");
        if (!html && !text) return; // image-only paste etc. — leave alone

        if (this.settings.skipBareUrls && text.trim() === url) return;

        evt.preventDefault();
        const content = html ? htmlToMarkdown(html) : text;
        editor.replaceSelection(
          content + renderCitation(this.settings.template, url)
        );
      })
    );

    // Explicit command for when autoAppend is off (bindable to a hotkey,
    // e.g. ⌘⇧B — ⌘⇧V is taken by "paste as plain text").
    this.addCommand({
      id: "paste-with-source",
      name: "Paste with source link",
      editorCallback: (editor) => {
        const { clipboard } = require("electron");
        const html = clipboard.readHTML();
        const text = clipboard.readText();
        if (!html && !text) {
          new Notice("Clipboard has no text to paste");
          return;
        }
        const content = html ? htmlToMarkdown(html) : text;
        const url = readSourceUrl();
        if (!url) {
          editor.replaceSelection(content);
          new Notice("No source URL on clipboard (not a Chrome copy?)");
          return;
        }
        editor.replaceSelection(
          content + renderCitation(this.settings.template, url)
        );
      },
    });
  }

  async saveSettings() {
    await this.saveData(this.settings);
  }
}

class SourcePasteSettingTab extends PluginSettingTab {
  constructor(app, plugin) {
    super(app, plugin);
    this.plugin = plugin;
  }

  display() {
    const { containerEl } = this;
    containerEl.empty();

    new Setting(containerEl)
      .setName("Append on every paste")
      .setDesc(
        "Automatically add the source link whenever the clipboard carries one. " +
          "When off, use the “Paste with source link” command instead."
      )
      .addToggle((t) =>
        t.setValue(this.plugin.settings.autoAppend).onChange(async (v) => {
          this.plugin.settings.autoAppend = v;
          await this.plugin.saveSettings();
        })
      );

    new Setting(containerEl)
      .setName("Citation style")
      .setDesc("Preset shapes for the appended citation.")
      .addDropdown((d) =>
        d
          .addOption("minimal", "Minimal toggle (bare collapsed line)")
          .addOption("dropdown", "Collapsible dropdown (callout box)")
          .addOption("line", "Plain quote line")
          .addOption("dataview", "Dataview field (source::)")
          .addOption("custom", "Custom template")
          .setValue(this.plugin.settings.style)
          .onChange(async (v) => {
            this.plugin.settings.style = v;
            if (v !== "custom") {
              this.plugin.settings.template = TEMPLATE_PRESETS[v];
            }
            await this.plugin.saveSettings();
            this.display(); // refresh the template box below
          })
      );

    new Setting(containerEl)
      .setName("Citation template")
      .setDesc(
        "Appended after the pasted content. Placeholders: {url}, {host}, {date}. " +
          "Use \\n for newlines."
      )
      .addTextArea((t) =>
        t
          .setValue(this.plugin.settings.template.replace(/\n/g, "\\n"))
          .onChange(async (v) => {
            this.plugin.settings.template = v;
            this.plugin.settings.style = "custom";
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("Skip bare URLs")
      .setDesc(
        "Don't append a citation when the copied text is just the URL itself."
      )
      .addToggle((t) =>
        t.setValue(this.plugin.settings.skipBareUrls).onChange(async (v) => {
          this.plugin.settings.skipBareUrls = v;
          await this.plugin.saveSettings();
        })
      );
  }
}

module.exports = SourcePastePlugin;
