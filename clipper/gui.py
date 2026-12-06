"""Source Manager GUI (Tkinter): sources library + clip review/export/publish."""
import os
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import export as export_mod
from . import cutter as cutter_mod
from . import library, publish as publish_mod, store, tt_upload as tt_mod, yt_upload as yt_mod
from .worker import SourceWorker

STATUS_RU = {
    "added": "Добавлено",
    "pending": "Ожидает анализа",
    "analyzing": "Анализируется",
    "downloaded": "Скачано (без нарезки)",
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

        # clip previews (thumbnails) state
        self._preview_imgs = {}       # clip_id -> tk.PhotoImage (keep references!)
        self._preview_queue = []      # [(clip_id, path), ...] waiting for ffmpeg
        self._preview_running = False

        self.info = ttk.Label(self, text="", padding=(8, 4))
        self.info.pack(side="bottom", fill="x")

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True)
        tab_src = ttk.Frame(nb)
        tab_clips = ttk.Frame(nb)
        nb.add(tab_src, text="Исходные видео")
        nb.add(tab_clips, text="Ролики")
        tab_pub = ttk.Frame(nb)
        nb.add(tab_pub, text="Публикации")

        # ---------- tab: sources ----------
        top = ttk.Frame(tab_src)
        top.pack(fill="x", padx=8, pady=6)
        ttk.Button(top, text="Добавить файл(ы)", command=self.add_files).pack(side="left")
        ttk.Button(top, text="Добавить ссылку", command=self.add_url).pack(side="left", padx=4)
        ttk.Button(top, text="📁 Найти скачанное", command=self.recover_downloads_ui).pack(side="left", padx=4)
        ttk.Button(top, text="Удалить", command=self.delete_selected).pack(side="left")

        ttk.Label(top, text="Тематика:").pack(side="left", padx=(16, 2))
        self.category = ttk.Combobox(top, values=store.DEFAULT_THEMES, width=18, state="readonly")
        self.category.current(0)
        self.category.pack(side="left")
        ttk.Button(top, text="Назначить выбранным", command=self.assign_category).pack(side="left", padx=4)
        ttk.Button(top, text="Права подтверждены", command=self.confirm_rights).pack(side="left")

        self.process_btn = ttk.Button(top, text="▶ Обработать", command=self.process_selected)
        self.process_btn.pack(side="left", padx=(16, 0))
        self.download_btn = ttk.Button(top, text="⬇ Скачать (без нарезки)", command=self.download_selected)
        self.download_btn.pack(side="left", padx=(6, 0))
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
        ttk.Button(ctop, text="🏷 Тематика клипа", command=self.clip_category_ui).pack(side="left", padx=4)
        ttk.Button(ctop, text="📋 Описание", command=self.show_caption).pack(side="left", padx=4)
        ttk.Button(ctop, text="Выгрузить одобренные → publish", command=self.export_approved).pack(side="left", padx=(20, 0))
        ttk.Button(ctop, text="🗑 Удалить из списка", command=self.delete_clips).pack(side="left", padx=4)

        ccols = ("id", "file", "dur", "res", "cat", "status")
        cheads = ("ID", "Файл", "Длит.", "Разрешение", "Тематика", "Статус")
        self.ctree = ttk.Treeview(tab_clips, columns=ccols, show="tree headings")
        self.ctree.heading("#0", text="Превью")
        self.ctree.column("#0", width=110, stretch=False)
        for c, h in zip(ccols, cheads):
            self.ctree.heading(c, text=h)
        self.ctree.column("id", width=36, anchor="center")
        self.ctree.column("file", width=460)
        self.ctree.column("dur", width=60, anchor="center")
        self.ctree.column("res", width=100, anchor="center")
        self.ctree.column("cat", width=150)
        self.ctree.column("status", width=180)
        self.ctree.pack(fill="both", expand=True, padx=8, pady=(4, 2))

        # ---------- tab: publications ----------
        ptop = ttk.Frame(tab_pub)
        ptop.pack(fill="x", padx=8, pady=6)
        ttk.Button(ptop, text="➕ Аккаунт YouTube", command=lambda: self.add_account_ui("youtube")).pack(side="left")
        ttk.Button(ptop, text="➕ Аккаунт TikTok", command=lambda: self.add_account_ui("tiktok")).pack(side="left", padx=4)
        ttk.Button(ptop, text="✅ Подключить YouTube (вход Google)", command=self.authorize_youtube).pack(side="left", padx=(20, 0))
        ttk.Button(ptop, text="🎵 Подключить TikTok (вход TikTok)", command=self.authorize_tiktok).pack(side="left", padx=4)
        ttk.Button(ptop, text="📥 Одобренные → очередь", command=self.enqueue_approved_ui).pack(side="left", padx=4)
        ttk.Button(ptop, text="➕ Запланировать вручную", command=self.schedule_manual).pack(side="left", padx=4)
        ttk.Button(ptop, text="▶ Опубликовать запланированные", command=self.publish_due_ui).pack(side="left", padx=(20, 0))
        ttk.Button(ptop, text="🔁 Повторить", command=self.retry_pub).pack(side="left", padx=4)
        ttk.Button(ptop, text="🗑 Убрать", command=self.delete_pub).pack(side="left", padx=4)

        atop = ttk.Frame(tab_pub)
        atop.pack(fill="x", padx=8, pady=(6, 0))
        ttk.Label(atop, text="Аккаунты:").pack(side="left")
        ttk.Button(atop, text="🗑 Удалить аккаунт", command=self.delete_account_ui).pack(side="left", padx=8)
        ttk.Button(atop, text="🏷 Тематика аккаунта", command=self.account_category_ui).pack(side="left")
        ttk.Button(atop, text="👤 Канал токена?", command=self.channel_check_ui).pack(side="left", padx=4)
        acols = ("aid", "aplatform", "aname", "acat", "atoken")
        aheads = ("ID", "Платформа", "Название", "Тематика", "Авторизация")
        self.atree = ttk.Treeview(tab_pub, columns=acols, show="headings", height=3)
        for c, h in zip(acols, aheads):
            self.atree.heading(c, text=h)
        self.atree.column("aid", width=36, anchor="center")
        self.atree.column("aplatform", width=80)
        self.atree.column("aname", width=240)
        self.atree.column("acat", width=170)
        self.atree.column("atoken", width=160)
        self.atree.pack(fill="x", padx=8, pady=(2, 2))

        pcols = ("id", "clip", "acc", "when", "status", "err")
        pheads = ("ID", "Клип", "Аккаунт", "Дата и время", "Статус", "Ошибка / ссылка")
        self.ptree = ttk.Treeview(tab_pub, columns=pcols, show="headings", height=6)
        for c, h in zip(pcols, pheads):
            self.ptree.heading(c, text=h)
        self.ptree.column("id", width=36, anchor="center")
        self.ptree.column("clip", width=340)
        self.ptree.column("acc", width=170)
        self.ptree.column("when", width=120, anchor="center")
        self.ptree.column("status", width=150)
        self.ptree.column("err", width=220)
        self.ptree.pack(fill="both", expand=True, padx=8, pady=(4, 2))
        self.ptree.bind("<Double-1>", lambda e: self.open_pub_link())

        # calendar
        calf = ttk.LabelFrame(tab_pub, text="Календарь публикаций")
        calf.pack(fill="x", padx=8, pady=(2, 6))
        self.cal_month = None
        self.canvas = tk.Canvas(calf, height=170, highlightthickness=0)
        self.canvas.pack(fill="x", padx=6, pady=4)
        self.canvas.bind("<Button-1>", self._cal_click)
        cnav = ttk.Frame(calf)
        cnav.pack(fill="x")
        ttk.Button(cnav, text="←", width=3, command=lambda: self._cal_shift(-1)).pack(side="left", padx=4)
        self.cal_label = ttk.Label(cnav, text="", font=("Segoe UI", 10, "bold"))
        self.cal_label.pack(side="left", padx=8)
        ttk.Button(cnav, text="→", width=3, command=lambda: self._cal_shift(1)).pack(side="left")

        self.worker = SourceWorker(on_progress=self._progress)
        self._pub_lock = threading.Lock()
        self.after(60000, self._auto_publish_tick)
        added = self._recover_downloads()
        self.refresh()
        if added:
            self.info.config(
                text=f"Нашёл {added} скачанное видео без записи в таблице - добавил. Выбери его и жми ✂ Создать клипы.")

    # ---------- helpers ----------

    def _recover_downloads(self) -> int:
        """Register already-downloaded videos (output/source.mp4 etc.) that have no
        row in the table - e.g. if the row was deleted or the program crashed
        right after downloading. Returns how many rows were added."""
        out = Path("output")
        if not out.exists():
            return 0
        vids = {".mp4", ".mkv", ".webm", ".mov"}
        candidates = [p for p in out.glob("source.*") if p.suffix.lower() in vids]
        for sub in sorted(out.iterdir()):
            if sub.is_dir():
                candidates += [p for p in sub.glob("source.*") if p.suffix.lower() in vids]
        rows = store.list_sources()
        # legacy flat layout: ALL old rows point at output\source.mp4, but the
        # file itself belongs to the video id recorded in source_id.txt -
        # if that video has no row (deleted/crashed), the file must be restored
        flat_id = ""
        flat_marker = out / "source_id.txt"
        if flat_marker.exists():
            flat_id = flat_marker.read_text(encoding="utf-8").strip()
        known = {os.path.normpath(r["path"]).casefold() for r in rows if r["path"]}
        added = 0
        for p in candidates:
            key = os.path.normpath(str(p)).casefold()
            if key in known and not (p.parent == out and flat_id):
                continue  # per-video folder (or no marker): path match is enough
            if p.parent == out and flat_id and any(
                (flat_id in (r["url"] or "")) or (r["title"] == flat_id) for r in rows
            ):
                continue  # flat file already owned by an existing row
            if p.stat().st_size < 1024:
                continue
            title = p.parent.name if p.parent.name != "output" else (flat_id or p.stem)
            sid = store.add_source(path=str(p), url="", title=title)
            if not sid:
                continue
            store.set_status(sid, "downloaded")
            meta = library.ffprobe_meta(p)
            if meta:
                # keep our title (video id) - ffprobe container titles are often generic
                store.set_meta(
                    sid,
                    duration=meta["duration"], width=meta["width"], height=meta["height"],
                    fps=meta["fps"], audio_streams=meta["audio_streams"],
                )
            known.add(key)
            added += 1
            print(f"      recovered download -> source #{sid}: {p}", flush=True)
        return added

    def recover_downloads_ui(self):
        n = self._recover_downloads()
        self.refresh()
        if n:
            messagebox.showinfo(
                "Найти скачанное",
                f"Добавил {n} скачанное видео в таблицу.\n"
                f"Оно в самом верху списка 'Исходные видео' (статус 'Скачано (без нарезки)').\n\n"
                f"Выбери его и жми ✂ Создать клипы.",
                parent=self,
            )
        else:
            messagebox.showinfo(
                "Найти скачанное",
                "Новых скачанных видео не нашёл - всё уже есть в таблице.\n\n"
                "Если не видишь строку 16: проверь, что ты на вкладке 'Исходные видео'\n"
                "(самая первая вкладка сверху), новые строки - вверху списка.",
                parent=self,
            )

    def _selected_ids(self) -> list[int]:
        return [self.tree.item(i)["values"][0] for i in self.tree.selection()]

    def _selected_clip_ids(self) -> list[int]:
        return [self.ctree.item(i)["values"][0] for i in self.ctree.selection()]

    def _progress(self, msg: str):
        self.after(0, lambda: self.info.config(text=msg))

    def _preview_img(self, cid: int, path: str):
        """PhotoImage for the clip's thumbnail, or None while it is not made yet."""
        png = Path("output") / "previews" / f"clip_{cid}.png"
        if png.exists():
            if cid not in self._preview_imgs:
                try:
                    self._preview_imgs[cid] = tk.PhotoImage(file=str(png))
                except Exception:
                    self._preview_imgs[cid] = None
            return self._preview_imgs[cid]
        return None

    def _kick_previews(self):
        """Make thumbnails in the background (max 20 per batch), then refresh."""
        if self._preview_running or not self._preview_queue:
            return
        self._preview_running = True
        jobs, self._preview_queue = self._preview_queue[:20], self._preview_queue[20:]

        def work():
            import os
            import subprocess
            from .cutter import _ffmpeg_bin
            pdir = Path("output") / "previews"
            pdir.mkdir(parents=True, exist_ok=True)
            for cid, path in jobs:
                out = pdir / f"clip_{cid}.png"
                if out.exists():
                    continue
                cmd = [_ffmpeg_bin(), "-y", "-ss", "1", "-i", path,
                       "-frames:v", "1", "-vf", "scale=100:-2", str(out)]
                try:
                    if os.name == "nt":
                        subprocess.run(cmd, capture_output=True, timeout=30,
                                       creationflags=0x08000000)  # CREATE_NO_WINDOW
                    else:
                        subprocess.run(cmd, capture_output=True, timeout=30)
                except Exception:
                    pass  # no thumbnail - just show the row without it
            try:
                self.after(0, self._previews_done)
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _previews_done(self):
        self._preview_running = False
        self.refresh()

    def _done_alert(self):
        """Sound + popup when a long job (cutting/uploading) finishes."""
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except Exception:
            try:
                self.bell()
            except Exception:
                pass
        try:
            messagebox.showinfo("Готово", "Задача завершена.\n\n"
                                + (self.info.cget("text") or ""), parent=self)
        except Exception:
            pass

    def _watch(self):
        if self.worker.busy.locked():
            self.after(700, self._watch)
        else:
            self.process_btn.config(state="normal")
            self.download_btn.config(state="normal")
            self.cancel_btn.config(state="disabled")
            self.refresh()
            self._done_alert()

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

    def download_selected(self):
        ids = self._selected_ids()
        if not ids:
            self.info.config(text="Выберите источник в таблице (сначала добавь ссылку).")
            return
        self.worker.cancel_event.clear()
        self.process_btn.config(state="disabled")
        self.download_btn.config(state="disabled")
        self.cancel_btn.config(state="normal")
        self.worker.start_download(ids[0])
        self._watch()

    def cancel_processing(self):
        self.worker.cancel()
        self.info.config(text="Останавливаю после текущего этапа...")

    # ---------- clips actions ----------

    def _clip_capacity(self, sid: int):
        """(сколько уже найдено фрагментов, [примерные длины клипов])"""
        import os
        max_len = int(os.environ.get("MAX_LEN", "60"))
        frs = [f for f in store.list_fragments(sid)
               if f["status"] in ("found", "used")]
        lens = [min(max_len, (f["end"] - f["start"]) + 11) for f in frs]
        return frs, lens

    def generate_selected(self):
        import os
        val = self.src_pick.get()
        if not val:
            self.info.config(text="Выберите источник в списке (вкладка Ролики).")
            return
        sid = int(val.split(" | ")[0])
        mode = messagebox.askyesnocancel(
            "Что нарезать",
            "ДА - только интересные моменты, которые нашёл ИИ\n"
            "НЕТ - простые клипы С НАЧАЛА ролика, подряд (по ~60 сек)\n"
            "        можно указать, сколько штук: 5 = первые 5 минут\n"
            "Отмена - ничего не делать",
            parent=self,
        )
        if mode is None:
            return
        full = not mode
        want = None
        if full:
            row = store.get_source(sid)
            from .pipeline import _probe_duration
            d = _probe_duration(row["path"]) if row and row["path"] else None
            if not d:
                messagebox.showinfo("Весь ролик", "Не получилось определить длину видео.", parent=self)
                return
            max_len = int(os.environ.get("MAX_LEN", "60"))
            n_auto = int(d // max_len) + (1 if d % max_len > 0 else 0)
            msg = (f"На сколько клипов нарезать С НАЧАЛА РОЛИКА?\n"
                   f"Каждый клип ~{max_len} сек. Например, введи 5 - получишь первые 5 минут,\n"
                   f"клипами по минуте (0-1, 1-2, 2-3, 3-4, 4-5 мин). Остаток ролика НЕ нарезается.\n"
                   f"(Enter или пусто = весь ролик целиком: примерно {n_auto} клипов по ~{max_len} сек)")
            ans = simpledialog.askstring("Клипы с начала ролика", msg, parent=self)
            if ans is None:
                return
            ans = ans.strip()
            if ans:
                try:
                    n = max(1, int(ans))
                except ValueError:
                    self.info.config(text="Не понял число - делю автоматически.")
                    n = n_auto
            else:
                n = n_auto
            covered = int(min(n * max_len, d))
            mm, ss = covered // 60, covered % 60
            if not messagebox.askyesno(
                "Клипы с начала ролика",
                f"Ролик {int(d)} сек -> {n} клипов по ~{max_len} сек С НАЧАЛА\n"
                f"(0:00 - {mm}:{ss:02d}). Остаток ролика нарезаться не будет.\n\nРезать?",
                parent=self,
            ):
                return
            want = n
        else:
            frs, lens = self._clip_capacity(sid)
            if not frs:
                if not messagebox.askyesno(
                    "Создать клипы",
                    "Фрагментов пока нет - сначала нажми «Обработать» (программа проанализирует видео и найдёт моменты).\n\nНарезать всё равно? (скорее всего найдётся 0 клипов)",
                    parent=self,
                ):
                    return
                want = None
            else:
                lo, hi = int(min(lens)), int(max(lens))
                avg = int(sum(lens) / len(lens))
                msg = (f"Найдено фрагментов: {len(frs)} - столько клипов уже можно нарезать.\n"
                       f"Примерная длина клипов: от {lo} до {hi} сек (в среднем ~{avg} сек).\n\n"
                       f"Сколько клипов сделать? (Enter или пусто = все {len(frs)})\n"
                       f"Если ввести число БОЛЬШЕ {len(frs)} - ИИ поищет новые моменты\n"
                       f"(это отдельный анализ, займёт время).")
                ans = simpledialog.askstring("Сколько клипов", msg, parent=self)
                if ans is None:
                    return  # Cancel - do nothing
                ans = ans.strip()
                if not ans:
                    want = None
                else:
                    try:
                        want = max(1, int(ans))
                    except ValueError:
                        self.info.config(text="Не понял число - нарезаю все найденные.")
                        want = None
        self.worker.cancel_event.clear()
        self.process_btn.config(state="disabled")
        self.cancel_btn.config(state="normal")
        self.worker.generate_clips_async(sid, want=want, full=full)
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

    # ---------- publications actions ----------

    def add_account_ui(self, platform: str):
        name = simpledialog.askstring(
            "Новый аккаунт",
            f"Название аккаунта {platform} (например: Gaming - основной):",
            parent=self,
        )
        if not name:
            return
        cat = self.category.get() or ""
        store.add_account(platform, name.strip(), cat)
        self.refresh()
        self.info.config(text=f"Аккаунт {name} добавлен.")

    def authorize_youtube(self):
        accs = [a for a in store.list_accounts("youtube") if a["active"]]
        if not accs:
            messagebox.showinfo("Нет аккаунтов", "Сначала добавьте аккаунт YouTube.")
            return
        names = [a["name"] for a in accs]
        name = names[0] if len(names) == 1 else simpledialog.askstring(
            "Аккаунт", "Какой аккаунт подключить?\n" + "\n".join(names), parent=self)
        if not name:
            return

        def do():
            try:
                from . import yt_upload
                yt_upload.authorize(name)
                real = yt_upload.channel_info(name)
                if real["title"].strip().lower() != name.strip().lower():
                    msg = (f"ВНИМАНИЕ! Google выдал токен для канала '{real['title']}', "
                           f"а не для '{name}'!\n\nЭто происходит, когда у одного Google-аккаунта "
                           "несколько каналов: выбор ПОЧТЫ в окне входа не выбирает КАНАЛ.\n"
                           "При следующем входе на странице 'Выберите канал' укажи нужный канал.")
                    self.after(0, lambda: messagebox.showwarning("Токен другого канала", msg))
                    self.after(0, lambda: self.info.config(
                        text=f"{name}: токен принадлежит каналу '{real['title']}' — это НЕ тот канал!"))
                else:
                    self.after(0, lambda: self.info.config(
                        text=f"YouTube подключён: {name} (канал подтверждён: {real['title']})."))
            except Exception as e:
                err = str(e)
                self.after(0, lambda: messagebox.showerror("Ошибка авторизации", err))

        threading.Thread(target=do, daemon=True).start()

    def authorize_tiktok(self):
        accs = [a for a in store.list_accounts("tiktok") if a["active"]]
        if not accs:
            messagebox.showinfo("Нет аккаунтов", "Сначала добавь аккаунт TikTok (кнопка «➕ Аккаунт TikTok»).")
            return
        names = [a["name"] for a in accs]
        name = names[0] if len(names) == 1 else simpledialog.askstring(
            "Аккаунт", "Какой аккаунт TikTok подключить?\n" + "\n".join(names), parent=self)
        if not name:
            return

        def do():
            try:
                tt_mod.authorize(name)
                real = tt_mod.user_info(name)
                self.after(0, lambda: self.info.config(
                    text=f"TikTok подключён: {name} (аккаунт TikTok: {real['display_name']})."
                         " Клипы будут грузиться приватно (SELF_ONLY) до аудита приложения."))
                self.after(0, lambda: messagebox.showinfo(
                    "TikTok подключён",
                    f"Аккаунт TikTok: {real['display_name']}\n\n"
                    "До проверки приложения TikTok грузит видео ПРИВАТНО (видно только тебе) - "
                    "это ограничение TikTok, после аудита будет полная автопубликация."))
            except Exception as e:
                err = str(e)
                self.after(0, lambda: messagebox.showerror("Ошибка входа TikTok", err))

        threading.Thread(target=do, daemon=True).start()

    def channel_check_ui(self):
        ids = self._selected_account_ids()
        if len(ids) != 1:
            self.info.config(text="Выбери ОДИН YouTube-аккаунт в списке выше.")
            return
        acc = next((a for a in store.list_accounts() if a["id"] == ids[0]), None)
        if not acc:
            return
        name = acc["name"]

        def do():
            try:
                real = yt_mod.channel_info(name)
                ok = real["title"].strip().lower() == name.strip().lower()
                msg = (f"Аккаунт в программе: {name}\nТокен реально указывает на канал: {real['title']}\n\n"
                       + ("Совпадают — всё правильно." if ok else
                          "НЕ СОВПАДАЮТ! Загрузки пойдут на другой канал. "
                          "Удали аккаунт, затем при входе в Google выбери правильный канал."))
                self.after(0, lambda: messagebox.showinfo("Проверка канала", msg))
            except Exception as e:
                err = str(e)
                self.after(0, lambda: messagebox.showerror("Проверка канала", err))

        threading.Thread(target=do, daemon=True).start()

    def enqueue_approved_ui(self):
        notes = publish_mod.enqueue_approved()
        self.info.config(text="\n".join(notes[:6]))
        self.refresh()

    def schedule_manual(self):
        clips = [c for c in store.list_clips() if c["status"] in ("approved", "pending_review")
                 and Path(c["path"]).exists()]
        if not clips:
            messagebox.showinfo("Нет клипов", "Нет клипов с файлами на диске.")
            return
        accs = store.list_accounts()
        if not accs:
            messagebox.showinfo("Нет аккаунтов", "Сначала добавьте аккаунты.")
            return
        win = tk.Toplevel(self)
        win.title("Запланировать публикацию")
        win.geometry("420x230")
        frm = ttk.Frame(win)
        frm.pack(fill="both", expand=True, padx=10, pady=10)
        ttk.Label(frm, text="Клип:").grid(row=0, column=0, sticky="w")
        clip_cb = ttk.Combobox(frm, width=46, state="readonly",
                               values=[f"#{c['id']} {Path(c['path']).name[:40]}" for c in clips])
        clip_cb.grid(row=0, column=1, pady=3)
        clip_cb.current(0)
        ttk.Label(frm, text="Аккаунт:").grid(row=1, column=0, sticky="w")
        acc_cb = ttk.Combobox(frm, width=46, state="readonly",
                              values=[f"{a['platform']} - {a['name']}" for a in accs])
        acc_cb.grid(row=1, column=1, pady=3)
        acc_cb.current(0)
        ttk.Label(frm, text="Дата (ГГГГ-ММ-ДД):").grid(row=2, column=0, sticky="w")
        date_e = ttk.Entry(frm, width=20)
        date_e.grid(row=2, column=1, sticky="w", pady=3)
        date_e.insert(0, publish_mod._pub_now().strftime("%Y-%m-%d"))  # date in the publish timezone (MSK)
        ttk.Label(frm, text="Время (ЧЧ:ММ):").grid(row=3, column=0, sticky="w")
        time_e = ttk.Entry(frm, width=20)
        time_e.grid(row=3, column=1, sticky="w", pady=3)
        time_e.insert(0, "18:00")

        def ok():
            try:
                when = f"{date_e.get().strip()} {time_e.get().strip()}"
                when = datetime.strptime(when, "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M")
            except ValueError:
                messagebox.showerror("Ошибка", "Неверный формат даты/времени.")
                return
            clip = clips[clip_cb.current()]
            acc = accs[acc_cb.current()]
            r = store.enqueue_publication(clip["id"], acc["id"], when)
            win.destroy()
            self.refresh()
            if r is None:
                messagebox.showwarning("Дубль", "Этот клип уже запланирован для этого аккаунта.")
            else:
                self.info.config(text=f"Запланировано: #{r} на {when}.")

        ttk.Button(frm, text="Запланировать", command=ok).grid(row=4, column=1, sticky="e", pady=10)

    def publish_due_ui(self):
        self.info.config(text="Публикую запланированные (YouTube)...")
        threading.Thread(target=self._auto_publish_run, daemon=True).start()

    def _auto_publish_tick(self):
        threading.Thread(target=self._auto_publish_run, daemon=True).start()
        self.after(60000, self._auto_publish_tick)

    def _auto_publish_run(self):
        with self._pub_lock:
            try:
                log = publish_mod.publish_due(progress_cb=self._pub_progress)
            except Exception as e:
                log = [f"ошибка: {str(e)[:100]}"]
        if log:
            def show():
                self.info.config(text=" | ".join(log))
                self.refresh()
            self.after(0, show)

    def _pub_progress(self, pct: int):
        self.after(0, lambda: self.info.config(text=f"Загрузка на YouTube: {pct}%"))

    def retry_pub(self):
        ids = self._selected_pub_ids()
        if not ids:
            self.info.config(text="Выберите публикацию в таблице.")
            return
        for pid in ids:
            store.retry_publication(pid)
        self.refresh()
        self.info.config(text=f"Возвращено в очередь: {len(ids)}.")

    def _selected_account_ids(self) -> list[int]:
        return [self.atree.item(i)["values"][0] for i in self.atree.selection()]

    def delete_account_ui(self):
        ids = self._selected_account_ids()
        if not ids:
            self.info.config(text="Выберите аккаунт в списке выше (Платформа/Название).")
            return
        if not messagebox.askyesno(
            "Удалить аккаунт",
            "Удалить выбранный аккаунт и все его публикации из очереди?\n"
            "Видеофайлы на диске останутся.",
        ):
            return
        for aid in ids:
            acc = next((a for a in store.list_accounts() if a["id"] == aid), None)
            store.delete_account(aid)
            if acc:
                try:
                    yt_mod.forget(acc["name"])  # drop the OAuth token too
                except Exception:
                    pass
                if (acc.get("platform") or "").lower() == "tiktok":
                    try:
                        tt_mod.forget(acc["name"])
                    except Exception:
                        pass
        self.refresh()
        self.info.config(text=f"Удалено аккаунтов: {len(ids)} (токены тоже удалены).")

    def account_category_ui(self):
        ids = self._selected_account_ids()
        if len(ids) != 1:
            self.info.config(text="Выберите ОДИН аккаунт в списке выше.")
            return
        acc = next((a for a in store.list_accounts() if a["id"] == ids[0]), None)
        if not acc:
            return
        win = tk.Toplevel(self)
        win.title("Тематика аккаунта")
        win.transient(self)
        win.grab_set()
        ttk.Label(win, text=f"{acc['platform']} - {acc['name']}").pack(padx=10, pady=(10, 2))
        cb = ttk.Combobox(win, values=store.DEFAULT_THEMES, state="readonly", width=24)
        cb.set(acc["category"] or store.DEFAULT_THEMES[0])
        cb.pack(padx=10, pady=4)

        def ok():
            store.set_account_category(acc["id"], cb.get())
            win.destroy()
            self.refresh()
            self.info.config(text="Тематика аккаунта обновлена.")

        ttk.Button(win, text="OK", command=ok).pack(pady=(4, 10))

    def clip_category_ui(self):
        ids = self._selected_clip_ids()
        if not ids:
            self.info.config(text="Выберите клипы в таблице (Ctrl+клик — несколько).")
            return
        win = tk.Toplevel(self)
        win.title("Тематика клипа")
        win.transient(self)
        win.grab_set()
        ttk.Label(win, text=f"Клипов выбрано: {len(ids)}").pack(padx=10, pady=(10, 2))
        cb = ttk.Combobox(win, values=store.DEFAULT_THEMES, state="readonly", width=24)
        cb.current(0)
        cb.pack(padx=10, pady=4)

        def ok():
            for cid in ids:
                store.set_clip_category(cid, cb.get())
            win.destroy()
            self.refresh()
            self.info.config(text="Тематика клипов обновлена.")

        ttk.Button(win, text="OK", command=ok).pack(pady=(4, 10))

    def delete_pub(self):
        ids = self._selected_pub_ids()
        if not ids:
            self.info.config(text="Выберите публикацию в таблице.")
            return
        for pid in ids:
            store.delete_publication(pid)
        self.refresh()

    def open_pub_link(self):
        ids = self._selected_pub_ids()
        if len(ids) != 1:
            return
        pub = store.get_publication(ids[0])
        if pub and pub["remote_id"]:
            if pub.get("platform", "").lower() == "youtube":
                publish_mod.webbrowser_open(f"https://youtube.com/shorts/{pub['remote_id']}")
            elif pub["remote_id"].startswith("http"):
                publish_mod.webbrowser_open(pub["remote_id"])

    def _selected_pub_ids(self) -> list[int]:
        return [self.ptree.item(i)["values"][0] for i in self.ptree.selection()]

    # ---------- calendar ----------

    def _cal_shift(self, delta: int):
        import calendar as _cal
        if self.cal_month is None:
            self.cal_month = (datetime.now().year, datetime.now().month)
        y, m = self.cal_month
        m += delta
        if m < 1:
            y, m = y - 1, 12
        elif m > 12:
            y, m = y + 1, 1
        self.cal_month = (y, m)
        self._draw_calendar()

    def _cal_click(self, event):
        day = None
        for x0, y0, cwid, chgt, d in getattr(self, "_cal_days", []):
            if x0 <= event.x < x0 + cwid and y0 <= event.y < y0 + chgt:
                day = d
                break
        if not day:
            return
        y, m = self.cal_month
        prefix = f"{y:04d}-{m:02d}-{day:02d}"
        rows = [p for p in store.list_publications()
                if (p.get("scheduled_at") or "").startswith(prefix)]
        if not rows:
            self.info.config(text=f"{prefix}: публикаций нет.")
            return
        lines = [f"#{p['id']} {p['scheduled_at'][11:16]} {p['platform']} - {p['account_name']}"
                 f" [{store.PUB_STATUS_RU.get(p['status'], p['status'])}]" for p in rows]
        messagebox.showinfo(prefix, "\n".join(lines))

    def _draw_calendar(self):
        import calendar as _cal
        if self.cal_month is None:
            self.cal_month = (datetime.now().year, datetime.now().month)
        y, m = self.cal_month
        ru = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
              "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]
        self.cal_label.config(text=f"{ru[m - 1]} {y}")
        cv = self.canvas
        cv.delete("all")
        counts: dict[str, int] = {}
        for p in store.list_publications():
            s = p.get("scheduled_at") or ""
            if s:
                counts[s[:10]] = counts.get(s[:10], 0) + 1
        w = max(cv.winfo_width(), 700)
        cw, ch = w / 7, 26
        self._cal_days = []
        for i, d in enumerate(["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]):
            cv.create_text(cw * i + cw / 2, 12, text=d, font=("Segoe UI", 9, "bold"))
        weeks = _cal.Calendar(firstweekday=0).monthdayscalendar(y, m)
        for r, week in enumerate(weeks):
            for c, day in enumerate(week):
                if not day:
                    continue
                x0, y0 = cw * c, 24 + r * ch
                key = f"{y:04d}-{m:02d}-{day:02d}"
                n = counts.get(key, 0)
                today = key == datetime.now().strftime("%Y-%m-%d")
                if n:
                    cv.create_rectangle(x0 + 4, y0 + 2, x0 + cw - 4, y0 + ch - 4, fill="#dff0d8", outline="")
                elif today:
                    cv.create_rectangle(x0 + 4, y0 + 2, x0 + cw - 4, y0 + ch - 4, fill="#e8e8ff", outline="")
                cv.create_text(x0 + cw / 2, y0 + ch / 2, text=str(day) + (f" ({n})" if n else ""),
                               font=("Segoe UI", 9))
                self._cal_days.append((x0, y0, cw, ch, day))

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
        missing_previews = []
        for r in store.list_clips():
            p = r["path"]
            img = self._preview_img(r["id"], p)
            if img is None and Path(p).exists():
                missing_previews.append((r["id"], p))
            vals = (
                r["id"], p, _fmt_dur(r["duration"]),
                f"{r['width'] or '?'}x{r['height'] or '?'}",
                r["category"] or "",
                CLIP_STATUS_RU.get(r["status"], r["status"]),
            )
            if img is not None:
                self.ctree.insert("", "end", image=img, values=vals)
            else:
                self.ctree.insert("", "end", values=vals)
        if missing_previews:
            self._preview_queue.extend(missing_previews)
            self._kick_previews()
        # source picker (cutting is allowed for these statuses -
        # "downloaded" = Download-only, cuttable without AI since sm36z)
        current = self.src_pick.get()
        options = [
            f"{r['id']} | {(r['title'] or r['url'] or r['path'])[:60]}"
            for r in rows if r["status"] in ("analyzed", "processed", "downloaded")
        ]
        self.src_pick["values"] = options
        if current in options:
            self.src_pick.set(current)
        elif options:
            self.src_pick.current(0)
        # accounts
        for i in self.atree.get_children():
            self.atree.delete(i)
        for a in store.list_accounts():
            tok = "-"
            if a["platform"].lower() == "youtube":
                tok = "да" if yt_mod.token_file(a["name"]).exists() else "нет"
            elif a["platform"].lower() == "tiktok":
                tok = "да" if tt_mod.token_file(a["name"]).exists() else "нет"
            self.atree.insert("", "end", values=(
                a["id"], a["platform"], a["name"], a["category"] or "", tok,
            ))
        # publications
        for i in self.ptree.get_children():
            self.ptree.delete(i)
        for r in store.list_publications():
            status = store.PUB_STATUS_RU.get(r["status"], r["status"])
            err = r["error"] or (f"https://youtube.com/shorts/{r['remote_id']}" if r["remote_id"] else "")
            self.ptree.insert("", "end", values=(
                r["id"], Path(r["clip_path"]).name, f"{r['platform']} - {r['account_name']}",
                r["scheduled_at"] or "-", status, err[:80],
            ))
        self._draw_calendar()

        # stats line
        st = store.stats()
        self.info.config(
            text=f"Исходников: {st['sources_total']} | проанализировано: {st['sources_analyzed']} | "
                 f"фрагментов: {st['fragments_total']} | роликов: {st['clips_total']} | "
                 f"одобрено: {st['clips_approved']} | отклонено: {st['clips_rejected']}"
        )


def _gpu_report() -> None:
    """Print once at startup whether clip rendering will use the GPU."""
    try:
        ok, reason = cutter_mod.nvenc_check()
    except Exception:
        return
    if ok:
        print("GPU-проверка: NVENC доступен - клипы рендерятся на видеокарте, процессор почти свободен", flush=True)
        return
    if reason == "ffmpeg":
        print("GPU-проверка: ffmpeg не найден - проверь папку ffmpeg\\bin", flush=True)
    elif reason == "build":
        print("GPU-проверка: в сборке ffmpeg\\bin НЕТ NVENC - клипы будут рендериться на ПРОЦЕССОРЕ (высокая нагрузка).", flush=True)
        print("  Исправление: скачай ffmpeg 'full build' с gyan.dev и замени файлы в ffmpeg\\bin", flush=True)
    elif reason == "driver":
        print("GPU-проверка: NVENC не работает (драйвер NVIDIA старый или не виден) - клипы будут рендериться на ПРОЦЕССОРЕ (высокая нагрузка).", flush=True)
        print("  Исправление: обнови драйвер видеокарты на nvidia.com (GTX 1050 Ti - Game Ready driver).", flush=True)
    else:
        print("GPU-проверка: NVENC не заработал - клипы будут рендериться на ПРОЦЕССОРЕ (высокая нагрузка нормальна).", flush=True)
        print("  Исправление: обнови драйвер NVIDIA; детали ошибки - в ffmpeg_error.txt рядом с клипом.", flush=True)


def run_gui() -> None:
    threading.Thread(target=_gpu_report, daemon=True).start()
    app = SourceManagerApp()
    app.mainloop()


if __name__ == "__main__":
    run_gui()
