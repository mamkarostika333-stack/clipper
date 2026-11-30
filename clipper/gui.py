"""Source Manager GUI (Tkinter): sources library + clip review/export."""
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import export as export_mod
from . import library, store
from .worker import SourceWorker

STATUS_RU = {
    "added": "Добавлено",
    "pending": "Ожидает анализа",
    "analyzing": "Анализируется",
    "analyzed": "Проанализировано",
    "processed": "Обработано",
    "error": "Ошибка",
    "archived": "Архивировано",
}

CLIP_STATUS_RU = {
    "created": "Создан",
    "pending_review": "Ожидает проверки",
    "approved": "Одобрен",
    "needs_fix": "Требует исправлений",
    "rejected": "Отклонён",
}


def _fmt_dur(seconds) -> str:
    if not seconds:
        return "-"
    seconds = int(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


class SourceManagerApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Source Manager 1.0")
        self.geometry("1080x560")
        store.connect().close()

        self.info = ttk.Label(self, text="", padding=(8, 4))
        self.info.pack(side="bottom", fill="x")

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True)
        tab_src = ttk.Frame(nb)
        tab_clips = ttk.Frame(nb)
        nb.add(tab_src, text="Исходные видео")
        nb.add(tab_clips, text="Ролики")

        # ---------- tab: sources ----------
        top = ttk.Frame(tab_src)
        top.pack(fill="x", padx=8, pady=6)
        ttk.Button(top, text="Добавить файл(ы)", command=self.add_files).pack(side="left")
        ttk.Button(top, text="Добавить ссылку", command=self.add_url).pack(side="left", padx=4)
        ttk.Button(top, text="Удалить", command=self.delete_selected).pack(side="left")

        ttk.Label(top, text="Тематика:").pack(side="left", padx=(16, 2))
        self.category = ttk.Combobox(top, values=store.DEFAULT_THEMES, width=18, state="readonly")
        self.category.current(0)
        self.category.pack(side="left")
        ttk.Button(top, text="Назначить выбранным", command=self.assign_category).pack(side="left", padx=4)
        ttk.Button(top, text="Права подтверждены", command=self.confirm_rights).pack(side="left")

        self.process_btn = ttk.Button(top, text="▶ Обработать", command=self.process_selected)
        self.process_btn.pack(side="left", padx=(16, 0))
        self.cancel_btn = ttk.Button(top, text="Стоп", command=self.cancel_processing, state="disabled")
        self.cancel_btn.pack(side="left", padx=4)

        cols = ("id", "name", "dur", "res", "fps", "cat", "rights", "status")
        heads = ("ID", "Файл / ссылка", "Длит.", "Разрешение", "FPS", "Тематика", "Права", "Статус")
        self.tree = ttk.Treeview(tab_src, columns=cols, show="headings")
        for c, h in zip(cols, heads):
            self.tree.heading(c, text=h)
        self.tree.column("id", width=36, anchor="center")
        self.tree.column("name", width=340)
        self.tree.column("dur", width=60, anchor="center")
        self.tree.column("res", width=100, anchor="center")
        self.tree.column("fps", width=50, anchor="center")
        self.tree.column("cat", width=130)
        self.tree.column("rights", width=70, anchor="center")
        self.tree.column("status", width=200)
        self.tree.pack(fill="both", expand=True, padx=8, pady=(4, 2))

        # ---------- tab: clips ----------
        ctop = ttk.Frame(tab_clips)
        ctop.pack(fill="x", padx=8, pady=6)
        ttk.Label(ctop, text="Источник:").pack(side="left")
        self.src_pick = ttk.Combobox(ctop, width=50, state="readonly")
        self.src_pick.pack(side="left", padx=4)
        ttk.Button(ctop, text="✂ Создать клипы", command=self.generate_selected).pack(side="left", padx=4)

        ttk.Button(ctop, text="Одобрить", command=lambda: self.set_clip_status_ui("approved")).pack(side="left", padx=(20, 0))
        ttk.Button(ctop, text="Отклонить", command=lambda: self.set_clip_status_ui("rejected")).pack(side="left", padx=4)
        ttk.Button(ctop, text="📋 Описание", command=self.show_caption).pack(side="left", padx=4)
        ttk.Button(ctop, text="Выгрузить одобренные → publish", command=self.export_approved).pack(side="left", padx=(20, 0))
        ttk.Button(ctop, text="🗑 Удалить из списка", command=self.delete_clips).pack(side="left", padx=4)

        ccols = ("id", "file", "dur", "res", "cat", "status")
        cheads = ("ID", "Файл", "Длит.", "Разрешение", "Тематика", "Статус")
        self.ctree = ttk.Treeview(tab_clips, columns=ccols, show="headings")
        for c, h in zip(ccols, cheads):
            self.ctree.heading(c, text=h)
        self.ctree.column("id", width=36, anchor="center")
        self.ctree.column("file", width=460)
        self.ctree.column("dur", width=60, anchor="center")
        self.ctree.column("res", width=100, anchor="center")
        self.ctree.column("cat", width=150)
        self.ctree.column("status", width=180)
        self.ctree.pack(fill="both", expand=True, padx=8, pady=(4, 2))

        self.worker = SourceWorker(on_progress=self._progress)
        self.refresh()

    # ---------- helpers ----------

    def _selected_ids(self) -> list[int]:
        return [self.tree.item(i)["values"][0] for i in self.tree.selection()]

    def _selected_clip_ids(self) -> list[int]:
        return [self.ctree.item(i)["values"][0] for i in self.ctree.selection()]

    def _progress(self, msg: str):
        self.after(0, lambda: self.info.config(text=msg))

    def _watch(self):
        if self.worker.busy.locked():
            self.after(700, self._watch)
        else:
            self.process_btn.config(state="normal")
            self.cancel_btn.config(state="disabled")
            self.refresh()

    # ---------- sources actions ----------

    def add_files(self):
        paths = filedialog.askopenfilenames(
            title="Выберите видео",
            filetypes=[("Video", "*.mp4 *.mkv *.mov *.webm *.avi"), ("All", "*.*")],
        )
        for p in paths:
            try:
                library.add_file(p, category=self.category.get())
            except Exception as e:
                messagebox.showerror("Ошибка", f"{p}: {e}")
        self.refresh()

    def add_url(self):
        url = simpledialog.askstring("Добавить ссылку", "Ссылка на видео (YouTube/Twitch):", parent=self)
        if not url:
            return
        try:
            library.add_url(url.strip(), category=self.category.get())
        except Exception as e:
            messagebox.showerror("Ошибка", str(e))
        self.refresh()

    def assign_category(self):
        ids = self._selected_ids()
        if not ids:
            self.info.config(text="Выберите строки в таблице.")
            return
        for sid in ids:
            store.set_category(sid, self.category.get())
        self.refresh()

    def confirm_rights(self):
        ids = self._selected_ids()
        if not ids:
            self.info.config(text="Выберите строки в таблице.")
            return
        note = simpledialog.askstring(
            "Права на использование",
            "Основание (лицензия/разрешение автора). Пусто = авторское разрешение:",
            parent=self,
        )
        if note is None:
            return
        for sid in ids:
            store.set_rights(sid, True, note or "author permission")
        self.refresh()

    def delete_selected(self):
        ids = self._selected_ids()
        if not ids:
            return
        if not messagebox.askyesno("Удалить", f"Удалить записей: {len(ids)}?"):
            return
        for sid in ids:
            store.delete_source(sid)
        self.refresh()

    def process_selected(self):
        ids = self._selected_ids()
        if not ids:
            self.info.config(text="Выберите источник в таблице.")
            return
        self.worker.cancel_event.clear()
        self.process_btn.config(state="disabled")
        self.cancel_btn.config(state="normal")
        self.worker.start(ids[0])
        self._watch()

    def cancel_processing(self):
        self.worker.cancel()
        self.info.config(text="Останавливаю после текущего этапа...")

    # ---------- clips actions ----------

    def generate_selected(self):
        val = self.src_pick.get()
        if not val:
            self.info.config(text="Выберите источник в списке (вкладка Ролики).")
            return
        sid = int(val.split(" | ")[0])
        self.worker.cancel_event.clear()
        self.process_btn.config(state="disabled")
        self.cancel_btn.config(state="normal")
        self.worker.generate_clips_async(sid)
        self._watch()

    def set_clip_status_ui(self, status: str):
        ids = self._selected_clip_ids()
        if not ids:
            self.info.config(text="Выберите клипы в таблице.")
            return
        for cid in ids:
            store.set_clip_status(cid, status)
        self.refresh()

    def delete_clips(self):
        ids = self._selected_clip_ids()
        if not ids:
            self.info.config(text="Выберите клипы в таблице (Ctrl+клик — несколько).")
            return
        if not messagebox.askyesno("Удалить", f"Убрать из списка клипов: {len(ids)}?\n(файлы на диске останутся)"):
            return
        for cid in ids:
            store.delete_clip(cid)
        self.refresh()

    def show_caption(self):
        ids = self._selected_clip_ids()
        if len(ids) != 1:
            self.info.config(text="Выберите ОДИН клип в таблице.")
            return
        clip = store.get_clip(ids[0])
        if not clip:
            self.info.config(text="Клип не найден.")
            return
        caption = (clip.get("caption") or "").strip()
        hashtags = (clip.get("hashtags") or "").strip()
        if not caption and not hashtags:
            frag = store.get_fragment(clip["fragment_id"]) if clip.get("fragment_id") else None
            if frag:
                caption = caption or (frag.get("caption") or "").strip()
                hashtags = hashtags or (frag.get("hashtags") or "").strip()
        if not caption and not hashtags:
            messagebox.showinfo(
                "Описание",
                "Для этого клипа ещё нет описания и хештегов.\n\n"
                "Они создаются ИИ при анализе видео. Нажмите «Обработать» "
                "для этого источника заново (кэш транскрипта сохранится, LLM-анализ перезапустится).",
            )
            return
        win = tk.Toplevel(self)
        win.title("Описание и хештеги")
        win.geometry("520x300")
        txt = tk.Text(win, wrap="word", font=("Segoe UI", 11))
        txt.pack(fill="both", expand=True, padx=8, pady=8)
        txt.insert("1.0", (caption + ("\n\n" + hashtags if hashtags else "")).strip())

        def copy():
            self.clipboard_clear()
            self.clipboard_append(txt.get("1.0", "end").strip())
            self.info.config(text="Описание и хештеги скопированы в буфер обмена.")

        ttk.Button(win, text="📋 Копировать всё", command=copy).pack(pady=(0, 8))

    def export_approved(self):
        exported, skipped = export_mod.export_approved()
        msg = f"Выгружено роликов: {len(exported)} в папку publish\\"
        if skipped:
            msg += "\nПропущены:\n" + "\n".join(skipped[:5])
        self.info.config(text=msg)
        if exported:
            messagebox.showinfo("Выгрузка", msg)

    # ---------- view ----------

    def refresh(self):
        # sources
        for i in self.tree.get_children():
            self.tree.delete(i)
        rows = store.list_sources()
        for r in rows:
            name = r["path"] or r["url"] or ""
            if r["title"] and r["title"] != r["url"]:
                name = f"{r['title']}  ({name})"
            self.tree.insert("", "end", values=(
                r["id"], name, _fmt_dur(r["duration"]),
                f"{r['width'] or '?'}x{r['height'] or '?'}", r["fps"] or "-",
                r["category"] or "",
                "да" if r["rights_confirmed"] else "нет",
                STATUS_RU.get(r["status"], r["status"]) + (f": {r['error'][:60]}" if r["error"] else ""),
            ))
        # clips
        for i in self.ctree.get_children():
            self.ctree.delete(i)
        for r in store.list_clips():
            p = r["path"]
            self.ctree.insert("", "end", values=(
                r["id"], p, _fmt_dur(r["duration"]),
                f"{r['width'] or '?'}x{r['height'] or '?'}",
                r["category"] or "",
                CLIP_STATUS_RU.get(r["status"], r["status"]),
            ))
        # source picker (analyzed/processed only)
        current = self.src_pick.get()
        options = [
            f"{r['id']} | {(r['title'] or r['url'] or r['path'])[:60]}"
            for r in rows if r["status"] in ("analyzed", "processed")
        ]
        self.src_pick["values"] = options
        if current in options:
            self.src_pick.set(current)
        elif options:
            self.src_pick.current(0)
        # stats line
        st = store.stats()
        self.info.config(
            text=f"Исходников: {st['sources_total']} | проанализировано: {st['sources_analyzed']} | "
                 f"фрагментов: {st['fragments_total']} | роликов: {st['clips_total']} | "
                 f"одобрено: {st['clips_approved']} | отклонено: {st['clips_rejected']}"
        )


def run_gui() -> None:
    app = SourceManagerApp()
    app.mainloop()


if __name__ == "__main__":
    run_gui()
