"""Source Manager GUI (Tkinter): library of sources, statuses, categories."""
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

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


def _fmt_dur(seconds) -> str:
    if not seconds:
        return "-"
    seconds = int(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


class SourceManagerApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Source Manager 1.0")
        self.geometry("1050x520")
        store.connect().close()

        top = ttk.Frame(self)
        top.pack(fill="x", padx=8, pady=6)

        ttk.Button(top, text="Добавить файл(ы)", command=self.add_files).pack(side="left")
        ttk.Button(top, text="Добавить ссылку", command=self.add_url).pack(side="left", padx=4)
        ttk.Button(top, text="Удалить", command=self.delete_selected).pack(side="left")

        ttk.Label(top, text="Тематика:").pack(side="left", padx=(16, 2))
        self.category = ttk.Combobox(
            top, values=store.DEFAULT_THEMES, width=18, state="readonly"
        )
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
        self.tree = ttk.Treeview(self, columns=cols, show="headings")
        for c, h in zip(cols, heads):
            self.tree.heading(c, text=h)
        self.tree.column("id", width=36, anchor="center")
        self.tree.column("name", width=330)
        self.tree.column("dur", width=60, anchor="center")
        self.tree.column("res", width=100, anchor="center")
        self.tree.column("fps", width=50, anchor="center")
        self.tree.column("cat", width=130)
        self.tree.column("rights", width=70, anchor="center")
        self.tree.column("status", width=140)
        self.tree.pack(fill="both", expand=True, padx=8, pady=(4, 2))

        self.info = ttk.Label(self, text="")
        self.info.pack(fill="x", padx=8, pady=(0, 6))
        self.worker = SourceWorker(on_progress=self._progress)
        self.refresh()

    # ---------- actions ----------

    def _selected_ids(self) -> list[int]:
        return [self.tree.item(i)["values"][0] for i in self.tree.selection()]

    def _apply_category(self):
        cat = self.category.get()
        return cat

    def _progress(self, msg: str):
        self.after(0, lambda: self.info.config(text=msg))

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

    def _watch(self):
        if self.worker.busy.locked():
            self.after(700, self._watch)
        else:
            self.process_btn.config(state="normal")
            self.cancel_btn.config(state="disabled")
            self.refresh()

    def add_files(self):
        paths = filedialog.askopenfilenames(
            title="Выберите видео",
            filetypes=[("Video", "*.mp4 *.mkv *.mov *.webm *.avi"), ("All", "*.*")],
        )
        for p in paths:
            try:
                library.add_file(p, category=self._apply_category())
            except Exception as e:
                messagebox.showerror("Ошибка", f"{p}: {e}")
        self.refresh()

    def add_url(self):
        url = simpledialog.askstring("Добавить ссылку", "Ссылка на видео (YouTube/Twitch):", parent=self)
        if not url:
            return
        try:
            library.add_url(url.strip(), category=self._apply_category())
        except Exception as e:
            messagebox.showerror("Ошибка", str(e))
        self.refresh()

    def assign_category(self):
        cat = self._apply_category()
        ids = self._selected_ids()
        if not ids:
            self.info.config(text="Выберите строки в таблице.")
            return
        for sid in ids:
            store.set_category(sid, cat)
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

    # ---------- view ----------

    def refresh(self):
        for i in self.tree.get_children():
            self.tree.delete(i)
        rows = store.list_sources()
        for r in rows:
            name = r["path"] or r["url"] or ""
            if r["title"]:
                name = f"{r['title']}  ({name})"
            self.tree.insert("", "end", values=(
                r["id"],
                name,
                _fmt_dur(r["duration"]),
                f"{r['width'] or '?'}x{r['height'] or '?'}",
                r["fps"] or "-",
                r["category"] or "",
                "да" if r["rights_confirmed"] else "нет",
                (STATUS_RU.get(r["status"], r["status"]) + (": " + r["error"][:60] if r["error"] else "")),
            ))
        st = store.stats()
        self.info.config(
            text=f"Исходников: {st['sources_total']} | проанализировано: {st['sources_analyzed']} | "
                 f"фрагментов: {st['fragments_total']} | роликов: {st['clips_total']} | одобрено: {st['clips_approved']}"
        )


def run_gui() -> None:
    app = SourceManagerApp()
    app.mainloop()


if __name__ == "__main__":
    run_gui()
