from __future__ import annotations

import json
import sys
import uuid
import calendar
import zipfile
import traceback
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk
import xml.etree.ElementTree as ET

APP_NAME = "DakaPython"
DATE_FMT = "%Y-%m-%d"
HISTORY_BLUE = "#4A6984"
WINDOW_WIDTH = 920
WINDOW_HEIGHT = 1120


@dataclass
class CheckInEvent:
    id: str
    title: str
    created_at: str

    @staticmethod
    def create(title: str) -> "CheckInEvent":
        return CheckInEvent(
            id=str(uuid.uuid4()),
            title=title,
            created_at=datetime.now().isoformat(timespec="seconds"),
        )

    @staticmethod
    def from_dict(raw: dict) -> "CheckInEvent | None":
        event_id = str(raw.get("id", "")).strip()
        title = str(raw.get("title", "")).strip()
        if not event_id or not title:
            return None

        created_at = str(raw.get("created_at", "")).strip()
        if not created_at:
            created_at = datetime.now().isoformat(timespec="seconds")

        return CheckInEvent(id=event_id, title=title, created_at=created_at)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "created_at": self.created_at,
        }


@dataclass
class DayRecord:
    date_key: str
    event_states: dict[str, bool] = field(default_factory=dict)
    diary: str = ""

    @staticmethod
    def from_dict(date_key: str, raw: dict) -> "DayRecord":
        states_raw = raw.get("event_states", {})
        event_states: dict[str, bool] = {}
        if isinstance(states_raw, dict):
            for key, value in states_raw.items():
                event_states[str(key)] = bool(value)

        diary = str(raw.get("diary", ""))
        return DayRecord(date_key=date_key, event_states=event_states, diary=diary)

    def to_dict(self) -> dict:
        return {
            "date": self.date_key,
            "event_states": self.event_states,
            "diary": self.diary,
        }


class DakaStore:
    def __init__(self, data_path: Path | None = None) -> None:
        self.data_path = data_path or self.default_data_path()
        self.events: list[CheckInEvent] = []
        self.records: dict[str, DayRecord] = {}
        self.last_saved_at: datetime | None = None
        self._load()

    @staticmethod
    def default_data_path() -> Path:
        home = Path.home()
        if sys.platform == "darwin":
            base = home / "Library" / "Application Support" / APP_NAME
        else:
            base = home / f".{APP_NAME.lower()}"
        return base / "records.json"

    def _load(self) -> None:
        if not self.data_path.exists():
            return

        try:
            payload = json.loads(self.data_path.read_text(encoding="utf-8"))
        except Exception:
            return

        events_raw = payload.get("events", [])
        loaded_events: list[CheckInEvent] = []
        if isinstance(events_raw, list):
            for raw in events_raw:
                if isinstance(raw, dict):
                    event = CheckInEvent.from_dict(raw)
                    if event is not None:
                        loaded_events.append(event)
        self.events = loaded_events

        records_raw = payload.get("records", {})
        loaded_records: dict[str, DayRecord] = {}
        if isinstance(records_raw, dict):
            for key, raw in records_raw.items():
                if isinstance(raw, dict):
                    date_key = str(key)
                    loaded_records[date_key] = DayRecord.from_dict(date_key, raw)
        self.records = loaded_records
        self._prune_orphan_event_states()

    def save(self) -> None:
        payload = {
            "events": [event.to_dict() for event in self.events],
            "records": {key: value.to_dict() for key, value in self.records.items()},
        }

        self.data_path.parent.mkdir(parents=True, exist_ok=True)
        self.data_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self.last_saved_at = datetime.now()

    def add_event(self, title: str) -> bool:
        title_clean = title.strip()
        if not title_clean:
            return False

        self.events.append(CheckInEvent.create(title_clean))
        self.save()
        return True

    def add_events_bulk(self, titles: list[str]) -> tuple[int, int]:
        normalized = {event.title.strip().lower() for event in self.events}
        added = 0
        skipped = 0

        for title in titles:
            clean = title.strip()
            if not clean:
                skipped += 1
                continue
            key = clean.lower()
            if key in normalized:
                skipped += 1
                continue
            self.events.append(CheckInEvent.create(clean))
            normalized.add(key)
            added += 1

        if added > 0:
            self.save()
        return added, skipped

    def remove_event(self, event_id: str) -> None:
        self.events = [event for event in self.events if event.id != event_id]
        for day in self.records.values():
            day.event_states.pop(event_id, None)
        self.save()

    def clear_all_events(self) -> int:
        count = len(self.events)
        if count == 0:
            return 0

        self.events = []
        for day in self.records.values():
            day.event_states.clear()
        self.save()
        return count

    def set_event_completed(self, date_key: str, event_id: str, completed: bool) -> None:
        record = self._get_or_create_record(date_key)
        record.event_states[event_id] = completed
        self.save()

    def is_event_completed(self, date_key: str, event_id: str) -> bool:
        record = self.records.get(date_key)
        if record is None:
            return False
        return bool(record.event_states.get(event_id, False))

    def get_diary(self, date_key: str) -> str:
        record = self.records.get(date_key)
        return record.diary if record is not None else ""

    def set_diary(self, date_key: str, diary: str) -> None:
        record = self._get_or_create_record(date_key)
        record.diary = diary
        self.save()

    def completion_summary(self, date_key: str) -> tuple[int, int]:
        total = len(self.events)
        if total == 0:
            return (0, 0)

        completed = 0
        for event in self.events:
            if self.is_event_completed(date_key, event.id):
                completed += 1
        return (completed, total)

    def streak(self, until: date) -> int:
        days = 0
        cursor = until

        while True:
            key = format_date_key(cursor)
            completed, total = self.completion_summary(key)
            if total == 0 or completed != total:
                break
            days += 1
            cursor = cursor - timedelta(days=1)

        return days

    def history_rows(self, limit: int = 180) -> list[tuple[str, int, int, bool]]:
        keys = sorted(self.records.keys(), reverse=True)
        rows: list[tuple[str, int, int, bool]] = []
        for key in keys[:limit]:
            completed, total = self.completion_summary(key)
            diary = self.records[key].diary.strip()
            rows.append((key, completed, total, bool(diary)))
        return rows

    def has_recorded_content(self, date_key: str) -> bool:
        record = self.records.get(date_key)
        if record is None:
            return False
        if record.diary.strip():
            return True
        return any(record.event_states.values())

    def _get_or_create_record(self, date_key: str) -> DayRecord:
        record = self.records.get(date_key)
        if record is None:
            record = DayRecord(date_key=date_key)
            self.records[date_key] = record
        return record

    def _prune_orphan_event_states(self) -> None:
        event_ids = {event.id for event in self.events}
        for day in self.records.values():
            day.event_states = {
                event_id: value
                for event_id, value in day.event_states.items()
                if event_id in event_ids
            }


class DakaApp:
    def __init__(self, root: tk.Tk, store: DakaStore) -> None:
        self.root = root
        self.store = store
        self.selected_date = date.today()
        self.root.report_callback_exception = self.handle_callback_exception

        self.date_preview_var = tk.StringVar(value=f"日期预览: {format_date_key(self.selected_date)}")
        self.new_event_var = tk.StringVar(value="")
        self.summary_var = tk.StringVar(value="")
        self.selection_var = tk.StringVar(value="")
        self.saved_var = tk.StringVar(value="")
        self.path_var = tk.StringVar(value=f"本地数据: {self.store.data_path}")

        self._event_vars: dict[str, tk.BooleanVar] = {}
        self._loading_diary = False
        self._pending_diary_job: str | None = None
        self.calendar_popup: tk.Toplevel | None = None
        self.calendar_year = self.selected_date.year
        self.calendar_month = self.selected_date.month
        self.calendar_month_var = tk.StringVar(value="")
        self.calendar_frame: ttk.Frame | None = None

        self._build_ui()
        self.refresh_all()

    def _build_ui(self) -> None:
        self.root.title("")
        self.root.geometry(f"{WINDOW_WIDTH}x{WINDOW_HEIGHT}")
        self.root.minsize(WINDOW_WIDTH, WINDOW_HEIGHT)
        self.root.maxsize(WINDOW_WIDTH, WINDOW_HEIGHT)

        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Daka.Treeview", rowheight=24)
        style.map(
            "Daka.Treeview",
            background=[("selected", HISTORY_BLUE)],
            foreground=[("selected", "#ffffff")],
        )

        paned = ttk.PanedWindow(self.root, orient=tk.VERTICAL)
        paned.pack(fill=tk.BOTH, expand=True)

        top = ttk.Frame(paned, padding=12)
        bottom = ttk.Frame(paned, padding=12)
        paned.add(top, weight=3)
        paned.add(bottom, weight=2)

        header = ttk.Frame(top)
        header.pack(fill=tk.X)

        status_wrap = ttk.Frame(header)
        status_wrap.pack(side=tk.RIGHT)
        ttk.Label(status_wrap, textvariable=self.summary_var).pack(anchor="e")
        ttk.Label(status_wrap, textvariable=self.selection_var, foreground="#666666").pack(anchor="e")

        date_bar = ttk.Frame(top)
        date_bar.pack(fill=tk.X, pady=(10, 8))

        ttk.Button(date_bar, text="前一天", command=self.on_prev_day).pack(side=tk.LEFT)
        ttk.Button(date_bar, text="后一天", command=self.on_next_day).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(date_bar, text="今天", command=self.on_today).pack(side=tk.LEFT, padx=(6, 0))

        ttk.Label(date_bar, textvariable=self.date_preview_var, foreground="#666666").pack(side=tk.LEFT, padx=(12, 0))
        ttk.Button(date_bar, text="跳转日期", command=self.on_apply_date).pack(side=tk.LEFT, padx=(6, 0))

        event_bar = ttk.Frame(top)
        event_bar.pack(fill=tk.X, pady=(4, 8))

        ttk.Entry(event_bar, textvariable=self.new_event_var).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(event_bar, text="添加事件", command=self.on_add_event).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(event_bar, text="一键导入", command=self.on_import_events).pack(side=tk.LEFT, padx=(8, 0))

        top_body = ttk.Frame(top)
        top_body.pack(fill=tk.BOTH, expand=True)

        events_box = ttk.LabelFrame(top_body, text="事件列表")
        events_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 8))

        events_actions = ttk.Frame(events_box)
        events_actions.pack(fill=tk.X, padx=6, pady=(4, 2))
        ttk.Button(
            events_actions,
            text="一键删除",
            command=self.on_clear_all_events,
        ).pack(side=tk.RIGHT)

        self.event_canvas = tk.Canvas(events_box, borderwidth=0, highlightthickness=0)
        self.event_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        event_scroll = ttk.Scrollbar(events_box, orient=tk.VERTICAL, command=self.event_canvas.yview)
        event_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.event_canvas.configure(yscrollcommand=event_scroll.set)

        self.event_inner = ttk.Frame(self.event_canvas)
        self.event_window = self.event_canvas.create_window((0, 0), window=self.event_inner, anchor="nw")
        self.event_inner.bind("<Configure>", self._on_event_inner_configure)
        self.event_canvas.bind("<Configure>", self._on_event_canvas_configure)

        history_box = ttk.LabelFrame(top_body, text="历史记录")
        history_box.pack(side=tk.LEFT, fill=tk.BOTH)

        self.history_tree = ttk.Treeview(
            history_box,
            columns=("date", "completion", "diary"),
            show="headings",
            height=12,
            selectmode="browse",
            style="Daka.Treeview",
        )
        self.history_tree.heading("date", text="日期")
        self.history_tree.heading("completion", text="完成")
        self.history_tree.heading("diary", text="日记")
        self.history_tree.column("date", width=120, anchor="center")
        self.history_tree.column("completion", width=70, anchor="center")
        self.history_tree.column("diary", width=50, anchor="center")
        self.history_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.history_tree.bind("<<TreeviewSelect>>", self.on_select_history)

        history_scroll = ttk.Scrollbar(history_box, orient=tk.VERTICAL, command=self.history_tree.yview)
        history_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.history_tree.configure(yscrollcommand=history_scroll.set)

        diary_header = ttk.Frame(bottom)
        diary_header.pack(fill=tk.X)

        ttk.Label(diary_header, textvariable=self.saved_var, foreground="#666666").pack(side=tk.RIGHT)

        self.diary_text = tk.Text(bottom, wrap=tk.WORD, font=("PingFang SC", 13), undo=True)
        self.diary_text.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        self.diary_text.bind("<KeyRelease>", self.on_diary_changed)
        self.diary_text.bind("<FocusOut>", self.on_diary_focus_out)

        diary_scroll = ttk.Scrollbar(self.diary_text, orient=tk.VERTICAL, command=self.diary_text.yview)
        self.diary_text.configure(yscrollcommand=diary_scroll.set)
        diary_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        footer = ttk.Frame(bottom)
        footer.pack(fill=tk.X, pady=(8, 0))
        ttk.Label(footer, textvariable=self.path_var, foreground="#666666").pack(side=tk.LEFT)
        ttk.Button(footer, text="立即保存", command=self.force_save_diary).pack(side=tk.RIGHT)

    def _on_event_inner_configure(self, _event: tk.Event) -> None:
        self.event_canvas.configure(scrollregion=self.event_canvas.bbox("all"))

    def _on_event_canvas_configure(self, event: tk.Event) -> None:
        self.event_canvas.itemconfigure(self.event_window, width=event.width)

    def selected_date_key(self) -> str:
        return format_date_key(self.selected_date)

    def set_selected_date(self, new_date: date, refresh_history: bool = True) -> None:
        self.flush_pending_diary_save()
        self.selected_date = new_date
        self.refresh_date_preview()
        self.refresh_events()
        self.refresh_summary()
        self.load_diary()
        if refresh_history:
            self.refresh_history()

    def refresh_all(self) -> None:
        self.refresh_events()
        self.refresh_summary()
        self.load_diary()
        self.refresh_history()
        self.refresh_saved_label()

    def refresh_summary(self) -> None:
        completed, total = self.store.completion_summary(self.selected_date_key())
        streak = self.store.streak(self.selected_date)
        self.summary_var.set(f"完成 {completed}/{total}    连续全完成 {streak} 天")
        self.selection_var.set(f"当前日期: {self.selected_date_key()}")

    def refresh_events(self) -> None:
        self._event_vars.clear()
        for widget in self.event_inner.winfo_children():
            widget.destroy()

        if not self.store.events:
            ttk.Label(
                self.event_inner,
                text="暂无事件。请在上方输入事件后点击“添加事件”。",
                foreground="#666666",
            ).pack(anchor="w", padx=10, pady=10)
            return

        for event in self.store.events:
            row = ttk.Frame(self.event_inner)
            row.pack(fill=tk.X, padx=8, pady=4)

            variable = tk.BooleanVar(
                value=self.store.is_event_completed(self.selected_date_key(), event.id)
            )
            self._event_vars[event.id] = variable

            ttk.Checkbutton(
                row,
                text=event.title,
                variable=variable,
                command=lambda event_id=event.id, var=variable: self.on_toggle_event(event_id, var),
            ).pack(side=tk.LEFT, fill=tk.X, expand=True)

            ttk.Button(
                row,
                text="删除",
                command=lambda event_id=event.id: self.on_delete_event(event_id),
                width=6,
            ).pack(side=tk.RIGHT)

    def refresh_history(self) -> None:
        current = self.selected_date_key()
        selected_exists = False

        for iid in self.history_tree.get_children():
            self.history_tree.delete(iid)

        for date_key, completed, total, has_diary in self.store.history_rows(limit=240):
            diary_mark = "有" if has_diary else "-"
            self.history_tree.insert(
                "",
                tk.END,
                iid=date_key,
                values=(date_key, f"{completed}/{total}", diary_mark),
            )
            if date_key == current:
                selected_exists = True

        if selected_exists:
            self.history_tree.selection_set(current)
            self.history_tree.focus(current)
            self.history_tree.see(current)

    def load_diary(self) -> None:
        self._loading_diary = True
        try:
            self.diary_text.delete("1.0", tk.END)
            self.diary_text.insert("1.0", self.store.get_diary(self.selected_date_key()))
        finally:
            self._loading_diary = False

    def refresh_saved_label(self) -> None:
        if self.store.last_saved_at is None:
            self.saved_var.set("尚未保存")
            return
        self.saved_var.set(
            "上次保存: " + self.store.last_saved_at.strftime("%Y-%m-%d %H:%M:%S")
        )

    def on_add_event(self) -> None:
        if self.store.add_event(self.new_event_var.get()):
            self.new_event_var.set("")
            self.refresh_events()
            self.refresh_summary()
            self.refresh_history()
            self.refresh_saved_label()

    def on_import_events(self) -> None:
        try:
            path = filedialog.askopenfilename(
                title="选择要导入的文件",
                filetypes=[
                    ("支持文件", "*.md *.markdown *.xlsx"),
                    ("Markdown", "*.md *.markdown"),
                    ("Excel", "*.xlsx"),
                ],
            )
            if not path:
                return

            source = Path(path)
            suffix = source.suffix.lower()
            if suffix in {".md", ".markdown"}:
                titles = parse_events_from_md(source)
            elif suffix == ".xlsx":
                titles = parse_events_from_xlsx(source)
            else:
                self.show_alert("导入失败", "仅支持 .md、.markdown、.xlsx 文件")
                return
        except Exception as exc:
            self.show_alert("导入失败", f"文件解析失败：{exc}")
            return

        added, skipped = self.store.add_events_bulk(titles)
        self.refresh_events()
        self.refresh_summary()
        self.refresh_history()
        self.refresh_saved_label()
        self.show_alert(
            "导入完成",
            f"新增事件 {added} 条，跳过 {skipped} 条（空行或重复）。",
        )

    def on_delete_event(self, event_id: str) -> None:
        if not self.ask_confirm("确认删除", "确定删除这个事件吗？"):
            return
        self.store.remove_event(event_id)
        self.refresh_events()
        self.refresh_summary()
        self.refresh_history()
        self.refresh_saved_label()

    def on_clear_all_events(self) -> None:
        try:
            if not self.ask_confirm("确认一键删除", "确定删除所有事件吗？此操作不可撤销。"):
                return
            removed = self.store.clear_all_events()
            self.refresh_events()
            self.refresh_summary()
            self.refresh_history()
            self.refresh_saved_label()
            self.show_alert("已完成", f"已删除 {removed} 条事件。")
        except Exception as exc:
            self.show_alert("操作失败", f"一键删除时出错：{exc}")

    def on_toggle_event(self, event_id: str, variable: tk.BooleanVar) -> None:
        self.store.set_event_completed(self.selected_date_key(), event_id, variable.get())
        self.refresh_summary()
        self.refresh_history()
        self.refresh_saved_label()

    def on_prev_day(self) -> None:
        self.set_selected_date(self.selected_date - timedelta(days=1))

    def on_next_day(self) -> None:
        self.set_selected_date(self.selected_date + timedelta(days=1))

    def on_today(self) -> None:
        self.set_selected_date(date.today())

    def on_apply_date(self) -> None:
        self.open_calendar_popup()

    def on_select_history(self, _event: tk.Event) -> None:
        selected = self.history_tree.selection()
        if not selected:
            return

        date_key = selected[0]
        parsed = parse_date_key(date_key)
        if parsed is None:
            return
        if parsed == self.selected_date:
            return

        self.set_selected_date(parsed, refresh_history=False)

    def on_diary_changed(self, _event: tk.Event) -> None:
        if self._loading_diary:
            return
        self.schedule_diary_save()

    def on_diary_focus_out(self, _event: tk.Event) -> None:
        self.flush_pending_diary_save()

    def schedule_diary_save(self) -> None:
        if self._pending_diary_job is not None:
            self.root.after_cancel(self._pending_diary_job)
        self._pending_diary_job = self.root.after(450, self.save_diary)

    def flush_pending_diary_save(self) -> None:
        if self._pending_diary_job is None:
            return
        self.root.after_cancel(self._pending_diary_job)
        self._pending_diary_job = None
        self.save_diary()

    def save_diary(self) -> None:
        self._pending_diary_job = None
        content = self.diary_text.get("1.0", "end-1c")
        self.store.set_diary(self.selected_date_key(), content)
        self.refresh_history()
        self.refresh_saved_label()

    def force_save_diary(self) -> None:
        self.flush_pending_diary_save()
        if self._pending_diary_job is None:
            self.save_diary()

    def refresh_date_preview(self) -> None:
        self.date_preview_var.set(f"日期预览: {format_date_key(self.selected_date)}")

    def open_calendar_popup(self) -> None:
        if self.calendar_popup is not None and self.calendar_popup.winfo_exists():
            self.calendar_popup.deiconify()
            self.calendar_popup.lift()
            self.calendar_popup.focus_force()
            return

        self.calendar_year = self.selected_date.year
        self.calendar_month = self.selected_date.month

        popup = tk.Toplevel(self.root)
        popup.title("选择日期")
        popup.resizable(False, False)
        popup.transient(self.root)
        popup.grab_set()
        popup.protocol("WM_DELETE_WINDOW", self.close_calendar_popup)
        self.calendar_popup = popup

        header = ttk.Frame(popup, padding=10)
        header.pack(fill=tk.X)
        ttk.Button(header, text="上月", command=self.calendar_prev_month).pack(side=tk.LEFT)
        ttk.Button(header, text="下月", command=self.calendar_next_month).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(header, text="今天", command=self.calendar_go_today).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Label(
            header,
            textvariable=self.calendar_month_var,
            font=("PingFang SC", 14, "bold"),
        ).pack(side=tk.RIGHT)

        self.calendar_frame = ttk.Frame(popup, padding=(10, 0, 10, 10))
        self.calendar_frame.pack(fill=tk.BOTH, expand=True)
        self.render_calendar_grid()

    def close_calendar_popup(self) -> None:
        if self.calendar_popup is None:
            return
        self.calendar_popup.destroy()
        self.calendar_popup = None
        self.calendar_frame = None

    def calendar_prev_month(self) -> None:
        if self.calendar_month == 1:
            self.calendar_year -= 1
            self.calendar_month = 12
        else:
            self.calendar_month -= 1
        self.render_calendar_grid()

    def calendar_next_month(self) -> None:
        if self.calendar_month == 12:
            self.calendar_year += 1
            self.calendar_month = 1
        else:
            self.calendar_month += 1
        self.render_calendar_grid()

    def calendar_go_today(self) -> None:
        today = date.today()
        self.calendar_year = today.year
        self.calendar_month = today.month
        self.render_calendar_grid()

    def render_calendar_grid(self) -> None:
        if self.calendar_frame is None:
            return

        for widget in self.calendar_frame.winfo_children():
            widget.destroy()

        self.calendar_month_var.set(f"{self.calendar_year}年{self.calendar_month}月")

        week_titles = ["日", "一", "二", "三", "四", "五", "六"]
        for idx, name in enumerate(week_titles):
            ttk.Label(self.calendar_frame, text=name, foreground="#666666").grid(
                row=0, column=idx, padx=2, pady=(0, 6)
            )

        month_matrix = calendar.Calendar(firstweekday=6).monthdatescalendar(
            self.calendar_year, self.calendar_month
        )
        for row_idx, week in enumerate(month_matrix, start=1):
            for col_idx, day_value in enumerate(week):
                in_month = day_value.month == self.calendar_month
                day_key = format_date_key(day_value)
                has_content = self.store.has_recorded_content(day_key)
                text = str(day_value.day)
                if day_value == self.selected_date:
                    text = f"[{day_value.day}]"

                fg = "#111111"
                bg = "#f5f5f5"
                if has_content:
                    bg = HISTORY_BLUE
                    fg = "#ffffff"
                if not in_month:
                    fg = "#9a9a9a"
                    if has_content:
                        bg = HISTORY_BLUE
                        fg = "#d9e6f2"
                if day_value == self.selected_date:
                    bg = HISTORY_BLUE
                    fg = "#ffffff"

                cell = tk.Label(
                    self.calendar_frame,
                    text=text,
                    width=5,
                    bg=bg,
                    fg=fg,
                    relief=tk.GROOVE,
                    borderwidth=1,
                    cursor="hand2",
                    font=("PingFang SC", 11),
                )
                cell.grid(row=row_idx, column=col_idx, padx=2, pady=2, sticky="nsew")
                cell.bind("<Button-1>", lambda _e, picked=day_value: self.on_pick_calendar_day(picked))

    def on_pick_calendar_day(self, picked: date) -> None:
        self.set_selected_date(picked)
        target = format_date_key(picked)
        if target in self.history_tree.get_children():
            self.history_tree.selection_set(target)
            self.history_tree.focus(target)
            self.history_tree.see(target)
        self.close_calendar_popup()

    def handle_callback_exception(
        self,
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_traceback: object,
    ) -> None:
        trace = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
        error_path = self.store.data_path.parent / "app_error.log"
        try:
            error_path.parent.mkdir(parents=True, exist_ok=True)
            with error_path.open("a", encoding="utf-8") as f:
                f.write("\n=== CALLBACK ERROR ===\n")
                f.write(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                f.write("\n")
                f.write(trace)
                f.write("\n")
        except Exception:
            pass
        self.show_alert("程序异常", f"发生错误，详情已记录到：\n{error_path}")

    def show_alert(self, title: str, message: str) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()

        body = ttk.Frame(dialog, padding=14)
        body.pack(fill=tk.BOTH, expand=True)
        ttk.Label(body, text=message, justify=tk.LEFT, wraplength=380).pack(anchor="w")
        ttk.Button(body, text="确定", command=dialog.destroy).pack(anchor="e", pady=(12, 0))

        dialog.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dialog.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - dialog.winfo_height()) // 2
        dialog.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.root.wait_window(dialog)

    def ask_confirm(self, title: str, message: str) -> bool:
        result = {"value": False}
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()

        body = ttk.Frame(dialog, padding=14)
        body.pack(fill=tk.BOTH, expand=True)
        ttk.Label(body, text=message, justify=tk.LEFT, wraplength=380).pack(anchor="w")

        actions = ttk.Frame(body)
        actions.pack(anchor="e", pady=(12, 0))
        ttk.Button(actions, text="取消", command=dialog.destroy).pack(side=tk.RIGHT)
        ttk.Button(
            actions,
            text="确定",
            command=lambda: self._confirm_and_close(dialog, result),
        ).pack(side=tk.RIGHT, padx=(0, 8))

        dialog.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dialog.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - dialog.winfo_height()) // 2
        dialog.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.root.wait_window(dialog)
        return result["value"]

    def _confirm_and_close(self, dialog: tk.Toplevel, result: dict[str, bool]) -> None:
        result["value"] = True
        dialog.destroy()


def format_date_key(value: date) -> str:
    return value.strftime(DATE_FMT)


def parse_date_key(raw: str) -> date | None:
    text = raw.strip()
    try:
        return datetime.strptime(text, DATE_FMT).date()
    except ValueError:
        return None


def parse_events_from_md(path: Path) -> list[str]:
    content = path.read_text(encoding="utf-8")
    titles: list[str] = []
    for raw in content.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(("#", ">")):
            continue

        candidate = line
        if line.startswith(("- ", "* ", "+ ")):
            candidate = line[2:].strip()
        elif (
            len(line) > 2
            and line[0].isdigit()
            and ". " in line[:5]
        ):
            dot = line.find(". ")
            candidate = line[dot + 2:].strip()

        if "|" in candidate:
            parts = [part.strip() for part in candidate.split("|") if part.strip()]
            if parts:
                candidate = parts[0]

        if candidate:
            titles.append(candidate)
    return titles


def parse_events_from_xlsx(path: Path) -> list[str]:
    with zipfile.ZipFile(path) as zf:
        if "xl/workbook.xml" not in zf.namelist():
            raise ValueError("不是有效的 Excel xlsx 文件")

        shared_strings = load_shared_strings(zf)
        sheet_path = resolve_first_sheet_path(zf)
        sheet_xml = zf.read(sheet_path)

    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    root = ET.fromstring(sheet_xml)
    titles: list[str] = []
    for row in root.findall(".//m:sheetData/m:row", ns):
        cell = row.find("m:c", ns)
        if cell is None:
            continue
        value = extract_cell_string(cell, ns, shared_strings).strip()
        if value:
            titles.append(value)
    return titles


def load_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    name = "xl/sharedStrings.xml"
    if name not in zf.namelist():
        return []

    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    root = ET.fromstring(zf.read(name))
    results: list[str] = []
    for item in root.findall("m:si", ns):
        chunks = [node.text or "" for node in item.findall(".//m:t", ns)]
        results.append("".join(chunks))
    return results


def resolve_first_sheet_path(zf: zipfile.ZipFile) -> str:
    ns = {
        "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
        "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
        "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
    }
    workbook_root = ET.fromstring(zf.read("xl/workbook.xml"))
    first_sheet = workbook_root.find("m:sheets/m:sheet", ns)
    if first_sheet is None:
        raise ValueError("Excel 中未找到工作表")
    rid = first_sheet.attrib.get(f"{{{ns['r']}}}id", "")
    if not rid:
        raise ValueError("Excel 工作表关系缺失")

    rel_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    target = ""
    for rel in rel_root.findall("pr:Relationship", ns):
        if rel.attrib.get("Id") == rid:
            target = rel.attrib.get("Target", "")
            break
    if not target:
        raise ValueError("Excel 工作表路径缺失")

    if target.startswith("/"):
        return target.lstrip("/")
    if target.startswith("xl/"):
        return target
    return f"xl/{target}"


def extract_cell_string(cell: ET.Element, ns: dict[str, str], shared_strings: list[str]) -> str:
    cell_type = cell.attrib.get("t", "")
    if cell_type == "inlineStr":
        chunks = [node.text or "" for node in cell.findall(".//m:t", ns)]
        return "".join(chunks)

    value_node = cell.find("m:v", ns)
    if value_node is None or value_node.text is None:
        return ""
    raw = value_node.text
    if cell_type == "s":
        try:
            idx = int(raw)
            if 0 <= idx < len(shared_strings):
                return shared_strings[idx]
            return ""
        except ValueError:
            return ""
    return raw


def main() -> None:
    store = DakaStore()
    root = tk.Tk()
    app = DakaApp(root, store)
    root.protocol("WM_DELETE_WINDOW", lambda: on_close(root, app))
    root.mainloop()


def on_close(root: tk.Tk, app: DakaApp) -> None:
    app.flush_pending_diary_save()
    root.destroy()


if __name__ == "__main__":
    main()
