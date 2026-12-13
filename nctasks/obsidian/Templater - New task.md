<%*
// New Nextcloud task: asks for title, list, due date and priority, then files the note in the tasks folder.
// The nextcloud-tasks-obsidian sync picks it up from there and creates the task.
const folder = "Tasks";  // your TASKS_DIR

let title = tp.file.title;
if (!title || title.startsWith("Untitled")) {
  title = (await tp.system.prompt("Task") || "").trim();
}
if (!title) {
  new Notice("No task title given; nothing created.");
  return;
}

// Lists already in use, read from existing task notes (Inbox first)
const lists = [...new Set(
  app.vault.getMarkdownFiles()
    .filter(f => f.path.startsWith(folder + "/"))
    .map(f => app.metadataCache.getFileCache(f)?.frontmatter?.list)
    .filter(Boolean)
)].sort((a, b) => a === "Inbox" ? -1 : b === "Inbox" ? 1 : a.localeCompare(b));
const list = (await tp.system.suggester(lists, lists, false, "List")) || "Inbox";

let due = ((await tp.system.prompt("Due date (YYYY-MM-DD, optional)", "")) || "").trim();
if (due && !/^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2})?$/.test(due)) {
  new Notice(`"${due}" is not YYYY-MM-DD; left the due date empty.`);
  due = "";
}

const priority = await tp.system.suggester(
  ["None", "High", "Medium", "Low"], ["", "high", "medium", "low"], false, "Priority");

// File name = task title (characters not allowed in file names become "-")
let name = title.replace(/[\\/:*?"<>|#^\[\]]/g, "-").replace(/[. ]+$/, "");
if (await tp.file.exists(`${folder}/${name}.md`)) name += " " + tp.date.now("HHmmss");
await tp.file.move(`${folder}/${name}`);

tR += `---
type: task
done: false
list: ${list}
created: ${tp.date.now("YYYY-MM-DD")}
due: ${due}
priority: ${priority || ""}
---
`;
-%>
