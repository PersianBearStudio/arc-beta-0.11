/**
 * Spoken work narration.
 *
 * Turns agent tool events into short, natural phrases the voice reads while a
 * turn is running — «دارم فایل رو می‌نویسم»، «فایل رو نوشتم، حالا دارم تست‌ها
 * رو اجرا می‌کنم» — so A.R.C never goes silent between the request and the
 * final answer.
 */

export type VoiceLang = "fa" | "en";

export interface StepPhrase {
  /** First person, present: what A.R.C is doing right now. */
  doing: string;
  /** First person, past: what it just finished. */
  done: string;
  /** Gerund phrase used for "still busy" heartbeats. */
  busy: string;
}

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

/** A file name that sounds natural when read out loud. */
function speechName(value: unknown): string {
  const raw = text(value);
  if (!raw) return "";
  const trimmed = raw.replace(/[\\/]+$/, "");
  const parts = trimmed.split(/[\\/]/);
  let name = parts[parts.length - 1] || trimmed;
  name = name.replace(/\.[A-Za-z0-9]{1,8}$/, "") || name;
  name = name.replace(/_+/g, " ").trim();
  return name.length > 28 ? name.slice(0, 26) : name;
}

function fileArg(args: Record<string, unknown>): string {
  return speechName(args.path ?? args.file ?? args.file_path ?? args.target ?? args.name ?? args.dir ?? args.source);
}

function queryArg(args: Record<string, unknown>): string {
  const query = text(args.query ?? args.q ?? args.text ?? args.pattern ?? args.term);
  return query.length > 40 ? query.slice(0, 38) : query;
}

function appArg(args: Record<string, unknown>): string {
  const raw = text(args.app ?? args.name ?? args.target ?? args.url ?? args.path ?? args.command);
  if (!raw) return "";
  const value = raw.replace(/^[a-z]+:\/\//i, "").replace(/[\\/]+$/, "");
  const parts = value.split(/[\\/]/);
  const name = parts[parts.length - 1] || value;
  return name.length > 28 ? name.slice(0, 26) : name;
}

function filePhrase(lang: VoiceLang, file: string, present: string, past: string, gerund: string): StepPhrase {
  if (lang === "fa") {
    const object = file ? `فایل ${file}` : "فایل";
    return { doing: `دارم ${object} رو ${present}`, done: `${object} رو ${past}`, busy: `${gerund} ${object}` };
  }
  const object = file || "the file";
  return { doing: `I'm ${present} ${object}`, done: `${past} ${object}`, busy: `${gerund} ${object}` };
}

function plain(lang: VoiceLang, fa: [string, string, string], en: [string, string, string]): StepPhrase {
  const [doing, done, busy] = lang === "fa" ? fa : en;
  return { doing, done, busy };
}

/** Map a tool call to what the voice should say about it. `null` means stay quiet. */
export function toolPhrase(tool: string, args: Record<string, unknown>, lang: VoiceLang): StepPhrase | null {
  const file = fileArg(args);
  switch (tool) {
    case "fs_read":
      return filePhrase(lang, file, lang === "fa" ? "می‌خونم" : "reading", lang === "fa" ? "خوندم" : "read", lang === "fa" ? "خوندن" : "reading");
    case "fs_write":
      return filePhrase(lang, file, lang === "fa" ? "می‌نویسم" : "writing", lang === "fa" ? "نوشتم" : "finished", lang === "fa" ? "نوشتن" : "writing");
    case "edit":
    case "code_apply_patch":
      return filePhrase(
        lang,
        file,
        lang === "fa" ? "ویرایش می‌کنم" : "editing",
        lang === "fa" ? "ویرایش کردم" : "edited",
        lang === "fa" ? "ویرایش" : "editing",
      );
    case "fs_mkdir":
      return filePhrase(lang, file, lang === "fa" ? "می‌سازم" : "creating", lang === "fa" ? "ساختم" : "created", lang === "fa" ? "ساختن" : "creating");
    case "fs_move":
      return plain(lang, ["دارم فایل‌ها رو جابه‌جا می‌کنم", "فایل‌ها رو جابه‌جا کردم", "جابه‌جا کردن فایل‌ها"], ["I'm moving files", "moved the files", "moving files"]);
    case "fs_delete":
      return plain(lang, ["دارم فایل‌ها رو حذف می‌کنم", "فایل‌ها رو حذف کردم", "حذف کردن فایل‌ها"], ["I'm deleting files", "deleted the files", "deleting files"]);
    case "fs_list":
      return plain(lang, ["دارم پوشه رو نگاه می‌کنم", "پوشه رو دیدم", "دیدن پوشه"], ["I'm looking at the folder", "checked the folder", "checking the folder"]);
    case "glob":
    case "fs_search":
    case "grep":
      return plain(lang, ["دارم توی فایل‌ها می‌گردم", "فایل‌ها رو گشتم", "گشتن توی فایل‌ها"], ["I'm searching through the files", "searched the files", "searching through the files"]);
    case "shell_run":
    case "shell_run_cmd":
      return plain(
        lang,
        ["دارم یه دستور توی ترمینال اجرا می‌کنم", "دستور ترمینال رو اجرا کردم", "اجرای دستور ترمینال"],
        ["I'm running a terminal command", "ran the terminal command", "running a terminal command"],
      );
    case "process_list":
      return plain(lang, ["دارم پردازه‌های سیستم رو نگاه می‌کنم", "پردازه‌ها رو دیدم", "دیدن پردازه‌ها"], ["I'm checking the running processes", "checked the processes", "checking running processes"]);
    case "process_kill":
      return plain(lang, ["دارم یه پردازه رو می‌بندم", "پردازه رو بستم", "بستن پردازه"], ["I'm stopping a process", "stopped the process", "stopping a process"]);
    case "app_launch": {
      const app = appArg(args);
      if (lang === "fa") {
        return app
          ? { doing: `دارم ${app} رو باز می‌کنم`, done: `${app} رو باز کردم`, busy: `باز کردن ${app}` }
          : { doing: "دارم یه برنامه رو باز می‌کنم", done: "برنامه رو باز کردم", busy: "باز کردن برنامه" };
      }
      return app
        ? { doing: `I'm opening ${app}`, done: `opened ${app}`, busy: `opening ${app}` }
        : { doing: "I'm opening an app", done: "opened the app", busy: "opening the app" };
    }
    case "system_info":
      return plain(lang, ["دارم مشخصات سیستم رو می‌خونم", "مشخصات سیستم رو دیدم", "خوندن مشخصات سیستم"], ["I'm checking the system specs", "checked the system specs", "checking the system specs"]);
    case "workspace_set":
      return plain(lang, ["دارم پوشه‌ی کاری رو عوض می‌کنم", "پوشه‌ی کاری رو عوض کردم", "عوض کردن پوشه‌ی کاری"], ["I'm switching the working folder", "switched the working folder", "switching the working folder"]);
    case "clipboard_get":
      return plain(lang, ["دارم کلیپ‌بورد رو می‌خونم", "کلیپ‌بورد رو خوندم", "خوندن کلیپ‌بورد"], ["I'm reading the clipboard", "read the clipboard", "reading the clipboard"]);
    case "clipboard_set":
      return plain(lang, ["دارم توی کلیپ‌بورد می‌نویسم", "توی کلیپ‌بورد نوشتم", "نوشتن توی کلیپ‌بورد"], ["I'm writing to the clipboard", "wrote to the clipboard", "writing to the clipboard"]);
    case "web_search": {
      const query = queryArg(args);
      if (lang === "fa") {
        return query
          ? { doing: `دارم توی وب دنبال ${query} می‌گردم`, done: "توی وب جستجو کردم", busy: "جستجوی وب" }
          : { doing: "دارم توی وب جستجو می‌کنم", done: "توی وب جستجو کردم", busy: "جستجوی وب" };
      }
      return query
        ? { doing: `I'm searching the web for ${query}`, done: "searched the web", busy: "searching the web" }
        : { doing: "I'm searching the web", done: "searched the web", busy: "searching the web" };
    }
    case "web_fetch":
      return plain(lang, ["دارم یه صفحه‌ی وب رو می‌خونم", "صفحه‌ی وب رو خوندم", "خوندن صفحه‌ی وب"], ["I'm reading a web page", "read the web page", "reading a web page"]);
    case "browser_open":
      return plain(lang, ["دارم مرورگر رو باز می‌کنم", "مرورگر رو باز کردم", "باز کردن مرورگر"], ["I'm opening the browser", "opened the browser", "opening the browser"]);
    case "browser_read":
      return plain(lang, ["دارم صفحه رو می‌خونم", "صفحه رو خوندم", "خوندن صفحه"], ["I'm reading the page", "read the page", "reading the page"]);
    case "browser_click":
      return plain(lang, ["دارم روی صفحه کلیک می‌کنم", "روی صفحه کلیک کردم", "کلیک روی صفحه"], ["I'm clicking on the page", "clicked on the page", "clicking on the page"]);
    case "browser_type":
      return plain(lang, ["دارم توی صفحه تایپ می‌کنم", "توی صفحه تایپ کردم", "تایپ توی صفحه"], ["I'm typing into the page", "typed into the page", "typing into the page"]);
    case "browser_screenshot":
    case "screen_capture":
      return plain(lang, ["دارم از صفحه عکس می‌گیرم", "از صفحه عکس گرفتم", "گرفتن عکس صفحه"], ["I'm taking a screenshot", "took a screenshot", "taking a screenshot"]);
    case "browser_eval":
      return plain(lang, ["دارم یه کد توی صفحه اجرا می‌کنم", "کد صفحه رو اجرا کردم", "اجرای کد توی صفحه"], ["I'm running code in the page", "ran code in the page", "running code in the page"]);
    case "browser_wait":
      return plain(lang, ["دارم صبر می‌کنم صفحه لود بشه", "صفحه لود شد", "انتظار برای لود صفحه"], ["I'm waiting for the page to load", "the page loaded", "waiting for the page"]);
    case "browser_close":
      return plain(lang, ["دارم مرورگر رو می‌بندم", "مرورگر رو بستم", "بستن مرورگر"], ["I'm closing the browser", "closed the browser", "closing the browser"]);
    case "screen_describe":
      return plain(lang, ["دارم به صفحه نگاه می‌کنم", "به صفحه نگاه کردم", "نگاه کردن به صفحه"], ["I'm looking at the screen", "looked at the screen", "looking at the screen"]);
    case "send_image":
      return plain(lang, ["دارم عکس رو برات می‌فرستم", "عکس رو فرستادم", "فرستادن عکس"], ["I'm sending you the image", "sent the image", "sending the image"]);
    case "git_status":
    case "git_diff":
    case "git_log":
      return plain(lang, ["دارم وضعیت گیت رو نگاه می‌کنم", "وضعیت گیت رو دیدم", "دیدن وضعیت گیت"], ["I'm checking git status", "checked git status", "checking git status"]);
    case "git_commit":
      return plain(lang, ["دارم تغییرات رو کامیت می‌کنم", "تغییرات رو کامیت کردم", "کامیت کردن تغییرات"], ["I'm committing the changes", "committed the changes", "committing the changes"]);
    case "git_branch":
      return plain(lang, ["دارم روی برنچ‌ها کار می‌کنم", "کار برنچ‌ها رو انجام دادم", "کار روی برنچ‌ها"], ["I'm working with branches", "handled the branches", "working with branches"]);
    case "run_tests":
      return plain(lang, ["دارم تست‌ها رو اجرا می‌کنم", "تست‌ها رو اجرا کردم", "اجرای تست‌ها"], ["I'm running the tests", "ran the tests", "running the tests"]);
    case "project_detect":
      return plain(lang, ["دارم ساختار پروژه رو بررسی می‌کنم", "ساختار پروژه رو دیدم", "بررسی ساختار پروژه"], ["I'm inspecting the project", "inspected the project", "inspecting the project"]);
    case "code_read_symbols":
      return plain(lang, ["دارم ساختار کد رو می‌خونم", "ساختار کد رو خوندم", "خوندن ساختار کد"], ["I'm outlining the code", "outlined the code", "outlining the code"]);
    case "subagent":
      return plain(lang, ["دارم یه کار رو به دستیار فرعی می‌سپرم", "دستیار فرعی کارش رو انجام داد", "همکاری با دستیار فرعی"], ["I'm delegating this to a helper agent", "the helper agent finished", "working with a helper agent"]);
    case "batch":
      return plain(lang, ["دارم چند کار رو با هم انجام می‌دم", "کارهای هم‌زمان رو انجام دادم", "انجام کارهای هم‌زمان"], ["I'm doing a few things in parallel", "finished the parallel steps", "running steps in parallel"]);
    case "worktree_create":
    case "worktree_list":
    case "worktree_remove":
      return plain(lang, ["دارم روی ورک‌تری کار می‌کنم", "کار ورک‌تری رو انجام دادم", "کار روی ورک‌تری"], ["I'm working on a git worktree", "worked on the worktree", "working on a git worktree"]);
    case "memory_remember":
      return plain(lang, ["دارم این رو توی حافظه‌م نگه می‌دارم", "توی حافظه‌م ذخیره کردم", "ذخیره در حافظه"], ["I'm saving that to memory", "saved it to memory", "saving to memory"]);
    case "memory_recall":
      return plain(lang, ["دارم حافظه‌م رو می‌گردم", "حافظه‌م رو گشتم", "گشتن توی حافظه"], ["I'm checking my memory", "checked my memory", "searching memory"]);
    case "memory_forget":
      return plain(lang, ["دارم از حافظه‌م پاکش می‌کنم", "از حافظه‌م پاک کردم", "پاک کردن از حافظه"], ["I'm removing that from memory", "removed it from memory", "removing from memory"]);
    default:
      return null;
  }
}

function cap(value: string): string {
  return value ? value[0].toUpperCase() + value.slice(1) : value;
}

function sentence(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) return "";
  return /[.!?؟…]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

/** "What I'm doing now", optionally chained after what just finished. */
export function startLine(phrase: StepPhrase, lastDone: string, lang: VoiceLang): string {
  if (!lastDone) return sentence(cap(phrase.doing));
  return lang === "fa" ? sentence(`${lastDone}، حالا ${phrase.doing}`) : sentence(`${cap(lastDone)} — now ${phrase.doing}`);
}

export function failureLine(lang: VoiceLang): string {
  return lang === "fa" ? "یه خطا پیش اومد، دارم یه راه دیگه رو امتحان می‌کنم." : "Something went wrong — I'm trying another way.";
}

/** The line spoken when a tool finished (or failed). */
export function doneLine(phrase: StepPhrase, ok: boolean, lang: VoiceLang): string {
  if (!ok) return failureLine(lang);
  return sentence(cap(phrase.done));
}

/** Filler lines so thinking never turns into dead air. */
export function thinkingLine(lang: VoiceLang, still: boolean, afterTools: boolean): string {
  if (lang === "fa") {
    if (!still) return "دارم فکر می‌کنم.";
    return afterTools ? "دارم مرحله‌ی بعدی رو آماده می‌کنم." : "هنوز دارم فکر می‌کنم.";
  }
  if (!still) return "Let me think.";
  return afterTools ? "Getting the next step ready." : "Still thinking.";
}

export function stillToolLine(phrase: StepPhrase, lang: VoiceLang): string {
  return lang === "fa" ? sentence(`هنوز مشغول ${phrase.busy} هستم`) : sentence(`Still ${phrase.busy}`);
}

export function needsInputLine(kind: "approval" | "question", lang: VoiceLang): string {
  if (kind === "approval") {
    return lang === "fa" ? "برای ادامه به تأیید تو نیاز دارم." : "I need your approval to continue.";
  }
  return lang === "fa" ? "یه سؤال ازت دارم." : "I have a question for you.";
}
