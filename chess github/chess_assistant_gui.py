#!/usr/bin/env python3
"""Tkinter GUI for screen-reading chess assistant.

Build as a Windows exe with PyInstaller, e.g.:

    python -m PyInstaller --noconsole --onefile --name chess-assistant-screen \
        --paths . --collect-all mss --collect-all PIL --collect-all cv2 \
        --collect-all chess --collect-all pytesseract chess_assistant_gui.py
"""

from __future__ import annotations

import json
import math
import queue
import random
import struct
import sys
import wave
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, simpledialog, ttk
from typing import Optional

import chess
import chess.svg

from chess_assistant import ChessAssistant, Suggestion, _white_score, format_suggestion
from screen_assistant import (
    BoardRecognitionError,
    ScreenCaptureError,
    capture_screen,
    extract_fen_from_text,
    ocr_image,
    recognize_board,
)


BOARD_SIZE = 720
SQUARE = BOARD_SIZE // 8
LIGHT_SQUARE = "#f2ead8"
DARK_SQUARE = "#769656"
MOVE_COLOR = "#22c55e"
CHECK_COLOR = "#ef4444"
FONT_PIECE = ("DejaVu Sans", int(SQUARE * 0.62))
PUZZLES = [
    {
        "title": "Мат в один: ферзь",
        "fen": "7k/8/5K2/8/8/8/8/6Q1 w - - 0 1",
        "solution": "g1g7",
        "hint": "Ферзь на g7 даёт мат.",
    },
    {
        "title": "Мат в один: ферзь",
        "fen": "k7/8/1Q6/8/8/8/8/K7 w - - 0 1",
        "solution": "b6b8",
        "hint": "Ферзь на b8 даёт мат.",
    },
    {
        "title": "Мат в один: ферзь",
        "fen": "8/8/8/8/8/8/6k1/4K2Q w - - 0 1",
        "solution": "h1g1",
        "hint": "Ферзь на g1 даёт мат.",
    },
]

UNICODE_PIECES = {
    "P": "♙",
    "N": "♘",
    "B": "♗",
    "R": "♖",
    "Q": "♕",
    "K": "♔",
    "p": "♟",
    "n": "♞",
    "b": "♝",
    "r": "♜",
    "q": "♛",
    "k": "♚",
}


class RoundedButton(tk.Canvas):
    """Small rounded button for Tk, which has no native rounded ttk button."""

    def __init__(
        self,
        master: tk.Widget,
        text: str,
        command,
        style: Optional[str] = None,
        width: Optional[int] = None,
        bg: str = "#252b36",
        fg: str = "#f8fafc",
        active_bg: str = "#303746",
    ) -> None:
        self.command = command
        self.text = text
        self.style_name = style or "TButton"
        self.normal_bg = bg
        self.active_bg = active_bg
        self.text_fg = fg
        self._pressed = False
        self._hover = False

        text_width = len(text) * 8 + 28
        button_width = width if width is not None else max(58, text_width)
        super().__init__(
            master,
            width=button_width,
            height=34,
            highlightthickness=0,
            borderwidth=0,
            background=_master_background(master),
            cursor="hand2",
        )
        self.bind("<Enter>", lambda _event: self._set_hover(True))
        self.bind("<Leave>", lambda _event: self._set_hover(False))
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._apply_style_colors()
        self._redraw()

    def _apply_style_colors(self) -> None:
        style = self.style_name
        if style == "Accent.TButton":
            self.normal_bg = "#f5f5f5"
            self.active_bg = "#d4d4d4"
            self.text_fg = "#0a0a0a"
        elif style == "Danger.TButton":
            self.normal_bg = "#29292d"
            self.active_bg = "#3a3a40"
            self.text_fg = "#ffffff"
        elif style in {"Nav.TButton", "NavActive.TButton"}:
            self.normal_bg = "#171719"
            self.active_bg = "#252529"
            self.text_fg = "#f5f5f5" if style == "NavActive.TButton" else "#a1a1aa"
        else:
            self.normal_bg = "#252529"
            self.active_bg = "#303035"
            self.text_fg = "#f5f5f5"

    def _set_hover(self, hover: bool) -> None:
        self._hover = hover
        self._redraw()

    def _on_press(self, _event) -> None:
        self._pressed = True
        self._redraw()

    def _on_release(self, event) -> None:
        self._pressed = False
        self._redraw()
        if self.winfo_containing(event.x_root, event.y_root) is self:
            self.command()

    def _redraw(self) -> None:
        self.delete("all")
        width = max(2, int(float(self.cget("width"))))
        height = max(2, int(float(self.cget("height"))))
        bg = self.active_bg if self._hover or self._pressed else self.normal_bg
        _round_rect(self, 1, 1, width - 1, height - 1, 8, fill=bg, outline="#66666d" if self._hover else "#38383f")
        self.create_text(width / 2, height / 2, text=self.text, fill=self.text_fg, font=("Segoe UI", 9, "bold"))


def _round_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, radius: float, **kwargs) -> None:
    points = [
        x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
        x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
        x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1,
    ]
    canvas.create_polygon(points, smooth=True, **kwargs)


def _move_verdict(delta: int, side: chess.Color, checkmate: bool = False, check: bool = False, is_capture: bool = False) -> str:
    """Chess.com-style move classification from evaluation change."""

    # delta is white-perspective. A good move for Black lowers White's score.
    good_delta = delta if side == chess.WHITE else -delta
    if checkmate:
        return "Хороший ход"

    # Взятие не делает ход автоматически блестящим — считаем консервативнее.
    if is_capture:
        if good_delta >= 120:
            return "Сильный ход"
        if good_delta >= 50:
            return "Хороший ход"
        return "Нормальный ход"

    if good_delta >= 250:
        return "Бриллиант"
    if good_delta >= 120:
        return "Великолепный ход"
    if good_delta >= 50:
        return "Лучший ход"
    if good_delta >= 15:
        return "Хороший ход"
    if good_delta <= -250:
        return "Зевок"
    if good_delta <= -120:
        return "Грубая ошибка"
    if good_delta <= -50:
        return "Ошибка"
    if good_delta <= -15:
        return "Неточность"
    if check:
        return "Хороший ход"
    return "Нормальный ход"


def _move_mark(verdict: str) -> str:
    return {
        "Бриллиант": "!!",
        "Великолепный ход": "!",
        "Лучший ход": "★",
        "Хороший ход": "✓",
        "Нормальный ход": "•",
        "Неточность": "?!",
        "Ошибка": "?",
        "Грубая ошибка": "??",
        "Зевок": "??",
    }.get(verdict, "•")


def _move_color(verdict: str) -> str:
    if verdict == "Бриллиант":
        return "#1e88e5"  # Chess.com-like brilliant blue.
    if verdict in {"Великолепный ход", "Лучший ход"}:
        return "#16a34a"
    if verdict == "Хороший ход":
        return "#22c55e"
    if verdict == "Нормальный ход":
        return "#a1a1aa"
    if verdict == "Неточность":
        return "#f59e0b"
    if verdict == "Ошибка":
        return "#f97316"
    if verdict in {"Грубая ошибка", "Зевок"}:
        return "#dc2626"
    return "#a1a1aa"


def _ensure_wood_move_sound() -> Optional[str]:
    """Create a short synthetic wooden knock WAV for a move sound."""

    try:
        sound_path = Path.cwd() / "wood_move_sound.wav"
        if sound_path.exists() and sound_path.stat().st_size > 100:
            return str(sound_path)

        sample_rate = 22_050
        duration = 0.11
        rng = random.Random(42)
        frames = int(sample_rate * duration)
        pcm: list[bytes] = []

        for index in range(frames):
            t = index / sample_rate
            attack = min(1.0, t / 0.006)
            decay = math.exp(-t * 38)
            knock = math.sin(2 * math.pi * 115 * t) * math.exp(-t * 45)
            tick = math.sin(2 * math.pi * 720 * t) * math.exp(-t * 130)
            noise = rng.uniform(-1.0, 1.0) * math.exp(-t * 95)
            sample = (0.58 * knock + 0.22 * tick + 0.20 * noise) * attack * decay
            value = int(max(-1.0, min(1.0, sample)) * 32767)
            pcm.append(struct.pack("<h", value))

        with wave.open(str(sound_path), "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(b"".join(pcm))
        return str(sound_path)
    except (OSError, ValueError, wave.Error):
        return None


def _master_background(master: tk.Widget) -> str:
    try:
        bg = master.cget("background")
    except tk.TclError:
        bg = "#171719"
    return str(bg) if bg else "#171719"


class ChessAssistantApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Chess — офлайн")
        self.root.minsize(1180, 760)
        self.root.geometry("1360x860")
        self.root.configure(bg="#09090b")
        try:
            self.root.attributes("-alpha", 0.97)
        except tk.TclError:
            pass

        self._apply_modern_style()

        self.assistant = ChessAssistant()
        self.current_suggestion: Optional[Suggestion] = None
        self.queue: "queue.Queue[tuple[str, object]]" = queue.Queue()
        self.busy = False
        self.auto_after_id: Optional[str] = None
        self.poll_after_id: Optional[str] = None
        self.drag: Optional[dict[str, object]] = None
        self.piece_images: dict[str, tk.PhotoImage] = {}
        self.board_size = tk.IntVar(value=BOARD_SIZE)
        self.square = BOARD_SIZE // 8

        self.auto_refresh = tk.BooleanVar(value=False)
        self.use_ocr = tk.BooleanVar(value=True)
        self.depth = tk.IntVar(value=8)
        self.time_limit = tk.DoubleVar(value=0.05)
        self.auto_interval_ms = tk.IntVar(value=1500)
        self.screenshot_path = tk.StringVar(value=str(Path.cwd() / "screen_capture.png"))
        self.templates_dir = tk.StringVar(value="")
        self.stockfish_path = tk.StringVar(value="")
        self.screen_fen_override = tk.StringVar(value="")
        self.recognition_text = tk.StringVar(value="Распознавание: —")
        self.status_text = tk.StringVar(value="Готово")
        self.best_move_text = tk.StringVar(value="Лучший ход: —")
        self.turn_text = tk.StringVar(value="Ходят: Белые")
        self.evaluation_text = tk.StringVar(value="0.00")
        self.advice_text = tk.StringVar(value="Сделайте ход, чтобы получить совет.")
        self.game_mode = tk.StringVar(value="Игра с компьютером")
        self.ai_level = tk.IntVar(value=8)
        self.board_theme = tk.StringVar(value="Зелёная")
        self.piece_theme = tk.StringVar(value="Объёмные")
        self.sound_enabled = tk.BooleanVar(value=True)
        self.board_flipped = tk.BooleanVar(value=False)
        self.placement_mode = tk.BooleanVar(value=False)
        self.placement_piece = tk.StringVar(value="Q")
        self.hints_enabled = tk.BooleanVar(value=True)
        self.stockfish_enabled = tk.BooleanVar(value=True)
        self.show_eval = tk.BooleanVar(value=True)
        self.auto_bot_move = tk.BooleanVar(value=True)
        self.active_section = tk.StringVar(value="Главная")
        self.interface_density = tk.StringVar(value="Обычная")
        self.glass_transparency = tk.BooleanVar(value=True)
        self.compact_panels = tk.BooleanVar(value=False)
        self.quick_bot = tk.BooleanVar(value=False)
        self.offline_mode = tk.BooleanVar(value=True)
        self.local_profile_name = tk.StringVar(value="Игрок")
        self.user_color = chess.WHITE
        self.match_history_path = Path.cwd() / "offline_match_history.json"
        self.match_history: list[dict[str, object]] = self._load_match_history()
        self.puzzle_index = 0
        self.puzzle_solution: Optional[str] = None
        self.future_moves: list[chess.Move] = []
        self.last_move: Optional[chess.Move] = None
        self.last_move_verdict = ""
        self.last_move_score_text = ""
        self.right_highlights: set[int] = set()
        self.right_arrows: list[tuple[int, int]] = []
        self.right_drag_from: Optional[int] = None
        self.right_drag_to: Optional[int] = None
        self.evaluation_history: list[float] = [0.0]
        self.board_light = LIGHT_SQUARE
        self.board_dark = DARK_SQUARE
        self.highlight_hanging = tk.BooleanVar(value=True)
        self.hanging_pieces: set[int] = set()
        self.capture_effect_square: Optional[int] = None
        self.capture_effect_start: float = 0.0

        self._build_ui()
        self._refresh_board()
        self._apply_board_theme()
        self._apply_piece_theme()
        self._poll_queue()

        self.board_theme.trace_add("write", lambda *_args: self._apply_board_theme())
        self.piece_theme.trace_add("write", lambda *_args: self._apply_piece_theme())
        self.sound_enabled.trace_add("write", lambda *_args: self._set_status("Звук включен." if self.sound_enabled.get() else "Звук выключен."))
        self.ai_level.trace_add("write", lambda *_args: self._apply_ai_level())
        self.game_mode.trace_add("write", lambda *_args: self._apply_game_mode())

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        self._build_modern_ui()

    def _build_modern_ui(self) -> None:
        main = ttk.Frame(self.root, padding=12)
        main.pack(fill=tk.BOTH, expand=True)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(0, weight=1)

        self._build_sidebar(main)
        self._build_center(main)
        self._build_right_panel(main)

    def _build_legacy_ui(self) -> None:
        main = ttk.Frame(self.root, padding=8)
        main.pack(fill=tk.BOTH, expand=True)

        left = ttk.Frame(main)
        left.pack(side=tk.LEFT, fill=tk.Y)

        self.canvas = tk.Canvas(
            left,
            width=BOARD_SIZE,
            height=BOARD_SIZE,
            highlightthickness=1,
            highlightbackground="#334155",
            background="#0f172a",
            borderwidth=0,
        )
        self.canvas.pack()
        self.canvas.bind("<ButtonPress-1>", self._on_piece_press)
        self.canvas.bind("<B1-Motion>", self._on_piece_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_piece_release)
        self.piece_images = self._load_piece_images()

        size_row = ttk.Frame(left)
        size_row.pack(fill=tk.X, pady=(8, 0))
        ttk.Label(size_row, text="Размер доски:").pack(side=tk.LEFT)
        self.board_size_value = ttk.Label(size_row, text=str(BOARD_SIZE))
        self.board_size_value.pack(side=tk.RIGHT)
        self.board_size_scale = ttk.Scale(
            left,
            from_=320,
            to=900,
            orient=tk.HORIZONTAL,
            variable=self.board_size,
            command=self._set_board_size,
        )
        self.board_size_scale.pack(fill=tk.X, pady=(2, 0))

        self.fen_output = ttk.Label(left, text="FEN: " + self.assistant.fen(), anchor="w", wraplength=BOARD_SIZE)
        self.fen_output.pack(fill=tk.X, pady=(8, 0))

        right = ttk.Frame(main, padding=(10, 0, 0, 0))
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        title = ttk.Label(right, text="Экран → доска → лучший ход", style="Title.TLabel")
        title.pack(anchor="w")
        subtitle = ttk.Label(right, text="Быстрый Stockfish, drag-and-drop фигур, снимок экрана", style="Subtle.TLabel")
        subtitle.pack(anchor="w", pady=(2, 0))

        screen_box = ttk.LabelFrame(right, text="Экран", style="Card.TLabelframe", padding=10)
        screen_box.pack(fill=tk.X, pady=(8, 6))

        region_row = ttk.Frame(screen_box)
        region_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(region_row, text="Область доски L T W H (пусто = весь экран):").pack(anchor="w")
        self.region_left = ttk.Entry(region_row, width=7)
        self.region_top = ttk.Entry(region_row, width=7)
        self.region_width = ttk.Entry(region_row, width=7)
        self.region_height = ttk.Entry(region_row, width=7)
        for entry in (self.region_left, self.region_top, self.region_width, self.region_height):
            entry.pack(side=tk.LEFT, padx=(0, 4))

        self._button(region_row, "Снять область экрана", self.analyze_screen).pack(side=tk.LEFT, padx=(8, 0))

        override_row = ttk.Frame(screen_box)
        override_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(override_row, text="FEN override для экрана (пусто = распознавать экран):").pack(side=tk.LEFT)
        ttk.Entry(override_row, textvariable=self.screen_fen_override).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)

        path_row = ttk.Frame(screen_box)
        path_row.pack(fill=tk.X, pady=2)
        ttk.Label(path_row, text="Скриншот:").pack(side=tk.LEFT)
        ttk.Entry(path_row, textvariable=self.screenshot_path).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)
        self._button(path_row, "...", self._choose_screenshot, width=3).pack(side=tk.LEFT)

        template_row = ttk.Frame(screen_box)
        template_row.pack(fill=tk.X, pady=2)
        ttk.Label(template_row, text="Шаблоны фигур:").pack(side=tk.LEFT)
        ttk.Entry(template_row, textvariable=self.templates_dir).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)
        self._button(template_row, "...", self._choose_templates, width=3).pack(side=tk.LEFT)

        stockfish_row = ttk.Frame(screen_box)
        stockfish_row.pack(fill=tk.X, pady=2)
        ttk.Label(stockfish_row, text="Stockfish exe:").pack(side=tk.LEFT)
        ttk.Entry(stockfish_row, textvariable=self.stockfish_path).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)
        self._button(stockfish_row, "...", self._choose_stockfish, width=3).pack(side=tk.LEFT)

        options_row = ttk.Frame(screen_box)
        options_row.pack(fill=tk.X, pady=(4, 0))
        ttk.Checkbutton(options_row, text="OCR FEN", variable=self.use_ocr).pack(side=tk.LEFT)
        ttk.Checkbutton(options_row, text="Автообновление", variable=self.auto_refresh, command=self._toggle_auto).pack(side=tk.LEFT, padx=8)
        ttk.Label(options_row, text="мс:").pack(side=tk.LEFT)
        ttk.Entry(options_row, textvariable=self.auto_interval_ms, width=6).pack(side=tk.LEFT, padx=4)
        ttk.Label(options_row, text="глубина:").pack(side=tk.LEFT, padx=(8, 0))
        ttk.Entry(options_row, textvariable=self.depth, width=5).pack(side=tk.LEFT, padx=4)
        ttk.Label(options_row, text="время:").pack(side=tk.LEFT)
        ttk.Entry(options_row, textvariable=self.time_limit, width=5).pack(side=tk.LEFT, padx=4)

        actions = ttk.Frame(screen_box)
        actions.pack(fill=tk.X, pady=(6, 0))
        self._button(actions, "Снять экран + лучший ход", self.analyze_screen, style="Accent.TButton").pack(side=tk.LEFT)
        self._button(actions, "Только подсказка", self.suggest_current).pack(side=tk.LEFT, padx=4)
        self._button(actions, "Применить лучший", self.apply_best_move, style="Accent.TButton").pack(side=tk.LEFT, padx=4)

        board_box = ttk.LabelFrame(right, text="Позиция", style="Card.TLabelframe", padding=10)
        board_box.pack(fill=tk.X, pady=6)

        ttk.Label(board_box, text="FEN:").pack(side=tk.LEFT)
        self.fen_entry = ttk.Entry(board_box)
        self.fen_entry.insert(0, self.assistant.fen())
        self.fen_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)
        self._button(board_box, "Задать FEN", self.apply_fen).pack(side=tk.LEFT)
        self._button(board_box, "Старт", self.set_start_position).pack(side=tk.LEFT, padx=4)
        self._button(board_box, "Отменить", self.undo).pack(side=tk.LEFT, padx=4)
        self._button(board_box, "Копировать FEN", self.copy_fen).pack(side=tk.LEFT, padx=4)
        self._button(board_box, "Очистить доску и логи", self.clear_board_and_logs, style="Danger.TButton").pack(side=tk.LEFT, padx=4)

        move_box = ttk.Frame(right)
        move_box.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(move_box, text="Ход:").pack(side=tk.LEFT)
        self.move_entry = ttk.Entry(move_box, width=14)
        self.move_entry.pack(side=tk.LEFT, padx=4)
        self.move_entry.bind("<Return>", lambda _event: self.apply_move())
        self._button(move_box, "Сделать", self.apply_move).pack(side=tk.LEFT)
        ttk.Label(move_box, text="SAN/UCI: e4, Nf3, e2e4, O-O, e7e8q").pack(side=tk.LEFT, padx=8)

        status_box = ttk.LabelFrame(right, text="Статус", style="Card.TLabelframe", padding=10)
        status_box.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(status_box, textvariable=self.turn_text).pack(anchor="w")
        ttk.Label(status_box, textvariable=self.recognition_text, wraplength=520).pack(anchor="w")
        ttk.Label(status_box, textvariable=self.best_move_text, style="BestMove.TLabel", wraplength=520).pack(anchor="w", pady=(4, 0))
        ttk.Label(status_box, textvariable=self.status_text, wraplength=520).pack(anchor="w", pady=(4, 0))

        log_box = ttk.LabelFrame(right, text="Журнал", style="Card.TLabelframe", padding=10)
        log_box.pack(fill=tk.BOTH, expand=True)
        self.log = scrolledtext.ScrolledText(
            log_box,
            height=8,
            wrap=tk.WORD,
            background="#0b1220",
            foreground="#e5e7eb",
            insertbackground="#f8fafc",
            selectbackground="#2563eb",
            relief=tk.FLAT,
            borderwidth=0,
            font=("Cascadia Code", 9),
            padx=8,
            pady=8,
        )
        self.log.pack(fill=tk.BOTH, expand=True)
        self.log.insert(tk.END, "Готово. Выберите область доски на экране и нажмите «Снять экран + лучший ход».\n")
        self.log.configure(state=tk.DISABLED)

    def _build_sidebar(self, parent: ttk.Frame) -> None:
        sidebar = ttk.Frame(parent, style="Sidebar.TFrame", padding=(14, 16))
        sidebar.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        sidebar.columnconfigure(0, weight=1)
        sidebar.rowconfigure(8, weight=1)

        logo = ttk.Label(sidebar, text="♞ Chess", style="Logo.TLabel")
        logo.grid(row=0, column=0, sticky="w", pady=(0, 18))

        sections = ["Главная", "Быстрая игра", "Турниры", "Анализ", "Задачи", "Друзья", "Настройки"]
        icons = ["⌂", "♟", "♛", "⌁", "◎", "♣", "⚙"]
        for index, (icon, section) in enumerate(zip(icons, sections), start=1):
            button = ttk.Button(
                sidebar,
                text=f" {icon}  {section}",
                style="NavActive.TButton" if self.active_section.get() == section else "Nav.TButton",
                command=lambda s=section: self._set_section(s),
            )
            button.grid(row=index, column=0, sticky="ew", pady=3)

        premium = ttk.Frame(sidebar, style="Premium.TFrame", padding=12)
        premium.grid(row=9, column=0, sticky="ew", pady=(16, 0))
        premium.columnconfigure(0, weight=1)
        ttk.Label(premium, text="♛ Premium", style="PremiumTitle.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(premium, text="Откройте все возможности", style="Subtle.TLabel", wraplength=160).grid(row=1, column=0, sticky="w", pady=(4, 8))
        self._button(premium, "Улучшить аккаунт", lambda: self._set_section("Настройки"), style="Accent.TButton").grid(row=2, column=0, sticky="ew")

    def _build_center(self, parent: ttk.Frame) -> None:
        self._build_board_only_center(parent)
        return

    def _build_board_only_center(self, parent: ttk.Frame) -> None:
        center = ttk.Frame(parent, style="Card.TFrame", padding=16)
        center.grid(row=0, column=1, sticky="nsew", padx=(0, 12))
        center.columnconfigure(0, weight=1)
        center.rowconfigure(0, weight=0)
        center.rowconfigure(2, weight=0)
        center.rowconfigure(3, weight=1)
        center.rowconfigure(5, weight=1)

        header = ttk.Frame(center, style="Card.TFrame")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        header.columnconfigure(0, weight=1)
        title = ttk.Label(header, textvariable=self.active_section, style="Title.TLabel")
        title.grid(row=0, column=0, sticky="w")
        self.turn_text.set("Ходят: Белые")
        ttk.Label(header, textvariable=self.turn_text, style="Subtle.TLabel").grid(row=0, column=1, sticky="e")
        self._button(header, "Совет", self.suggest_current, style="Accent.TButton").grid(row=0, column=2, padx=(10, 0))
        self._button(header, "Экран + лучший ход", self.analyze_screen, style="Accent.TButton").grid(row=0, column=3, padx=(8, 0))

        mode_row = ttk.Frame(center, style="Card.TFrame")
        mode_row.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        mode_row.columnconfigure(1, weight=1)
        ttk.Label(mode_row, text="Режим:", style="Subtle.TLabel").grid(row=0, column=0, sticky="w")
        self.mode_combobox = ttk.Combobox(
            mode_row,
            textvariable=self.game_mode,
            values=["Быстрая игра", "Игра с компьютером", "Анализ партий", "Решение задач", "История матчей"],
            state="readonly",
            width=24,
        )
        self.mode_combobox.grid(row=0, column=1, sticky="w", padx=8)
        self.mode_combobox.bind("<<ComboboxSelected>>", lambda _event: self._apply_game_mode())
        ttk.Label(mode_row, text="Уровень ИИ:", style="Subtle.TLabel").grid(row=0, column=2, sticky="e")
        ttk.Scale(mode_row, from_=1, to=20, orient=tk.HORIZONTAL, variable=self.ai_level).grid(row=0, column=3, sticky="e", padx=8)
        self.ai_level_label = ttk.Label(mode_row, text=str(self.ai_level.get()), style="Subtle.TLabel")
        self.ai_level_label.grid(row=0, column=4, sticky="e")

        board_wrap = ttk.Frame(center, style="Card.TFrame")
        board_wrap.grid(row=2, column=0, sticky="nsew")
        board_wrap.columnconfigure(0, weight=0)
        board_wrap.rowconfigure(0, weight=0)
        board_wrap.configure(width=BOARD_SIZE, height=BOARD_SIZE)
        board_wrap.grid_propagate(False)

        self.board_wrap = board_wrap
        self.canvas = tk.Canvas(
            board_wrap,
            width=BOARD_SIZE,
            height=BOARD_SIZE,
            highlightthickness=1,
            highlightbackground="#333336",
            background="#151515",
            borderwidth=0,
        )
        self.canvas.grid(row=0, column=0, sticky="nw")
        self.canvas.grid_propagate(False)
        self.canvas.configure(scrollregion=(0, 0, BOARD_SIZE, BOARD_SIZE))
        self.canvas.bind("<ButtonPress-1>", self._on_piece_press)
        self.canvas.bind("<B1-Motion>", self._on_piece_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_piece_release)
        self.canvas.bind("<ButtonPress-3>", self._on_right_press)
        self.canvas.bind("<B3-Motion>", self._on_right_motion)
        self.canvas.bind("<ButtonRelease-3>", self._on_right_release)
        self.piece_images = self._load_piece_images()

        controls = ttk.Frame(center, style="Card.TFrame")
        controls.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        controls.columnconfigure(0, weight=1)
        controls.columnconfigure(1, weight=1)
        controls.columnconfigure(2, weight=1)
        controls.columnconfigure(3, weight=1)
        controls.columnconfigure(4, weight=1)
        self.board_size_value = ttk.Label(controls, text=f"Доска: {BOARD_SIZE}×{BOARD_SIZE}", style="Subtle.TLabel")
        self.board_size_value.grid(row=0, column=0, sticky="w", padx=4)
        self._button(controls, "Старт", self.set_start_position).grid(row=0, column=1, sticky="ew", padx=4)
        self._button(controls, "Отменить", self.undo).grid(row=0, column=2, sticky="ew", padx=4)
        self._button(controls, "Перевернуть доску", self._flip_board).grid(row=0, column=3, sticky="ew", padx=4)
        self._button(controls, "Расстановка позиции", self._toggle_placement_mode, style="Accent.TButton").grid(row=0, column=4, sticky="ew", padx=4)
        self._button(controls, "Очистить доску и логи", self.clear_board_and_logs, style="Danger.TButton").grid(row=1, column=0, columnspan=5, sticky="ew", padx=4, pady=(4, 0))

        input_row = ttk.Frame(center, style="Card.TFrame")
        input_row.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        input_row.columnconfigure(1, weight=1)
        ttk.Label(input_row, text="Ход:", style="Subtle.TLabel").grid(row=0, column=0, sticky="w")
        self.move_entry = ttk.Entry(input_row)
        self.move_entry.grid(row=0, column=1, sticky="ew", padx=8)
        self.move_entry.bind("<Return>", lambda _event: self.apply_move())
        self._button(input_row, "Сделать", self.apply_move, style="Accent.TButton").grid(row=0, column=2)
        self._button(input_row, "Применить лучший", self.apply_best_move).grid(row=0, column=3, padx=(8, 0))

        fen_row = ttk.Frame(center, style="Card.TFrame")
        fen_row.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        fen_row.columnconfigure(1, weight=1)
        ttk.Label(fen_row, text="FEN:", style="Subtle.TLabel").grid(row=0, column=0, sticky="w")
        self.fen_entry = ttk.Entry(fen_row)
        self.fen_entry.insert(0, self.assistant.fen())
        self.fen_entry.grid(row=0, column=1, sticky="ew", padx=8)
        self._button(fen_row, "Задать", self.apply_fen).grid(row=0, column=2)
        self._button(fen_row, "Копировать", self.copy_fen).grid(row=0, column=3, padx=(8, 0))
        self.fen_output = ttk.Label(center, text="FEN: " + self.assistant.fen(), style="Subtle.TLabel", anchor="w", wraplength=BOARD_SIZE)
        self.fen_output.grid(row=6, column=0, sticky="ew", pady=(8, 0))

        self._build_screen_panel(center)

    def _build_center_legacy(self, parent: ttk.Frame) -> None:
        center = ttk.Frame(parent, style="Card.TFrame", padding=16)
        center.grid(row=0, column=1, sticky="nsew", padx=(0, 12))
        center.columnconfigure(0, weight=1)
        center.rowconfigure(2, weight=1)

        header = ttk.Frame(center, style="Card.TFrame")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        header.columnconfigure(0, weight=1)
        title = ttk.Label(header, textvariable=self.active_section, style="Title.TLabel")
        title.grid(row=0, column=0, sticky="w")
        self.turn_text.set("Ходят: Белые")
        ttk.Label(header, textvariable=self.turn_text, style="Subtle.TLabel").grid(row=0, column=1, sticky="e")
        self._button(header, "Совет", self.suggest_current, style="Accent.TButton").grid(row=0, column=2, padx=(10, 0))
        self._button(header, "Экран + лучший ход", self.analyze_screen, style="Accent.TButton").grid(row=0, column=3, padx=(8, 0))

        mode_row = ttk.Frame(center, style="Card.TFrame")
        mode_row.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        mode_row.columnconfigure(1, weight=1)
        ttk.Label(mode_row, text="Режим:", style="Subtle.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Combobox(
            mode_row,
            textvariable=self.game_mode,
            values=["Быстрая игра", "Игра с компьютером", "Анализ партий", "Решение задач", "История матчей"],
            state="readonly",
            width=24,
        ).grid(row=0, column=1, sticky="w", padx=8)
        ttk.Label(mode_row, text="Уровень ИИ:", style="Subtle.TLabel").grid(row=0, column=2, sticky="e")
        ttk.Scale(mode_row, from_=1, to=20, orient=tk.HORIZONTAL, variable=self.ai_level, length=120).grid(row=0, column=3, sticky="e", padx=8)
        self.ai_level_label = ttk.Label(mode_row, text=str(self.ai_level.get()), style="Subtle.TLabel")
        self.ai_level_label.grid(row=0, column=4, sticky="e")

        board_wrap = ttk.Frame(center, style="Card.TFrame")
        board_wrap.grid(row=2, column=0, sticky="nsew")
        board_wrap.columnconfigure(0, weight=1)
        board_wrap.rowconfigure(0, weight=1)

        self.canvas = tk.Canvas(
            board_wrap,
            width=BOARD_SIZE,
            height=BOARD_SIZE,
            highlightthickness=1,
            highlightbackground="#3f4a5a",
            background="#151922",
            borderwidth=0,
        )
        self.canvas.grid(row=0, column=0, sticky="n")
        self.canvas.grid_propagate(False)
        self.canvas.configure(scrollregion=(0, 0, BOARD_SIZE, BOARD_SIZE))
        self.board_wrap = board_wrap
        board_wrap.configure(width=BOARD_SIZE, height=BOARD_SIZE)
        board_wrap.grid_propagate(False)
        self.canvas.bind("<ButtonPress-1>", self._on_piece_press)
        self.canvas.bind("<B1-Motion>", self._on_piece_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_piece_release)
        self.piece_images = self._load_piece_images()

        controls = ttk.Frame(center, style="Card.TFrame")
        controls.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        controls.columnconfigure(0, weight=1)
        controls.columnconfigure(1, weight=1)
        controls.columnconfigure(2, weight=1)
        controls.columnconfigure(3, weight=1)
        controls.columnconfigure(4, weight=1)
        self.board_size_value = ttk.Label(controls, text=f"Доска: {BOARD_SIZE}×{BOARD_SIZE}", style="Subtle.TLabel")
        self.board_size_value.grid(row=0, column=0, sticky="w", padx=4)
        self._button(controls, "Старт", self.set_start_position).grid(row=0, column=1, sticky="ew", padx=4)
        self._button(controls, "Отменить", self.undo).grid(row=0, column=2, sticky="ew", padx=4)
        self._button(controls, "Перевернуть доску", self._flip_board).grid(row=0, column=3, sticky="ew", padx=4)
        self._button(controls, "Расстановка позиции", self._toggle_placement_mode, style="Accent.TButton").grid(row=0, column=4, sticky="ew", padx=4)
        self._button(controls, "Очистить доску и логи", self.clear_board_and_logs, style="Danger.TButton").grid(row=1, column=0, columnspan=5, sticky="ew", padx=4, pady=(4, 0))

        input_row = ttk.Frame(center, style="Card.TFrame")
        input_row.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        input_row.columnconfigure(1, weight=1)
        ttk.Label(input_row, text="Ход:", style="Subtle.TLabel").grid(row=0, column=0, sticky="w")
        self.move_entry = ttk.Entry(input_row)
        self.move_entry.grid(row=0, column=1, sticky="ew", padx=8)
        self.move_entry.bind("<Return>", lambda _event: self.apply_move())
        self._button(input_row, "Сделать", self.apply_move, style="Accent.TButton").grid(row=0, column=2)
        self._button(input_row, "Применить лучший", self.apply_best_move).grid(row=0, column=3, padx=(8, 0))

        fen_row = ttk.Frame(center, style="Card.TFrame")
        fen_row.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        fen_row.columnconfigure(1, weight=1)
        ttk.Label(fen_row, text="FEN:", style="Subtle.TLabel").grid(row=0, column=0, sticky="w")
        self.fen_entry = ttk.Entry(fen_row)
        self.fen_entry.insert(0, self.assistant.fen())
        self.fen_entry.grid(row=0, column=1, sticky="ew", padx=8)
        self._button(fen_row, "Задать", self.apply_fen).grid(row=0, column=2)
        self._button(fen_row, "Копировать", self.copy_fen).grid(row=0, column=3, padx=(8, 0))
        self.fen_output = ttk.Label(center, text="FEN: " + self.assistant.fen(), style="Subtle.TLabel", anchor="w", wraplength=BOARD_SIZE)
        self.fen_output.grid(row=6, column=0, sticky="ew", pady=(8, 0))

        self._build_screen_panel(center)

    def _build_screen_panel(self, parent: ttk.Frame) -> None:
        screen_box = ttk.LabelFrame(parent, text="Экран и Stockfish", style="Card.TLabelframe", padding=10)
        screen_box.grid(row=5, column=0, sticky="ew", pady=(10, 0))
        screen_box.columnconfigure(1, weight=1)

        ttk.Label(screen_box, text="Область L T W H:", style="Subtle.TLabel").grid(row=0, column=0, sticky="w")
        region = ttk.Frame(screen_box, style="Card.TFrame")
        region.grid(row=0, column=1, sticky="w", padx=8)
        self.region_left = ttk.Entry(region, width=6)
        self.region_top = ttk.Entry(region, width=6)
        self.region_width = ttk.Entry(region, width=6)
        self.region_height = ttk.Entry(region, width=6)
        for index, entry in enumerate((self.region_left, self.region_top, self.region_width, self.region_height)):
            entry.grid(row=0, column=index, padx=2)
        self._button(screen_box, "Снять экран", self.analyze_screen, style="Accent.TButton").grid(row=0, column=2, sticky="e")

        ttk.Label(screen_box, text="Stockfish exe:", style="Subtle.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(screen_box, textvariable=self.stockfish_path).grid(row=1, column=1, sticky="ew", padx=8, pady=4)
        self._button(screen_box, "...", self._choose_stockfish, width=3).grid(row=1, column=2, sticky="e", pady=4)

        ttk.Label(screen_box, text="Шаблоны фигур:", style="Subtle.TLabel").grid(row=2, column=0, sticky="w")
        ttk.Entry(screen_box, textvariable=self.templates_dir).grid(row=2, column=1, sticky="ew", padx=8)
        self._button(screen_box, "...", self._choose_templates, width=3).grid(row=2, column=2, sticky="e")

        ttk.Label(screen_box, text="FEN override:", style="Subtle.TLabel").grid(row=3, column=0, sticky="w", pady=4)
        ttk.Entry(screen_box, textvariable=self.screen_fen_override).grid(row=3, column=1, sticky="ew", padx=8, pady=4)
        ttk.Checkbutton(screen_box, text="OCR FEN", variable=self.use_ocr).grid(row=3, column=2, sticky="e", pady=4)

        ttk.Label(screen_box, text="Скриншот:", style="Subtle.TLabel").grid(row=4, column=0, sticky="w")
        ttk.Entry(screen_box, textvariable=self.screenshot_path).grid(row=4, column=1, sticky="ew", padx=8)
        self._button(screen_box, "...", self._choose_screenshot, width=3).grid(row=4, column=2, sticky="e")

        opts = ttk.Frame(screen_box, style="Card.TFrame")
        opts.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        ttk.Checkbutton(opts, text="Автообновление", variable=self.auto_refresh, command=self._toggle_auto).pack(side=tk.LEFT)
        ttk.Label(opts, text="мс:", style="Subtle.TLabel").pack(side=tk.LEFT, padx=(10, 4))
        ttk.Entry(opts, textvariable=self.auto_interval_ms, width=6).pack(side=tk.LEFT)
        ttk.Label(opts, text="глубина:", style="Subtle.TLabel").pack(side=tk.LEFT, padx=(10, 4))
        ttk.Entry(opts, textvariable=self.depth, width=5).pack(side=tk.LEFT)
        ttk.Label(opts, text="время:", style="Subtle.TLabel").pack(side=tk.LEFT, padx=(10, 4))
        ttk.Entry(opts, textvariable=self.time_limit, width=5).pack(side=tk.LEFT)
        ttk.Label(opts, textvariable=self.recognition_text, style="Subtle.TLabel", wraplength=520).pack(side=tk.LEFT, padx=(12, 0))

    def _build_right_panel(self, parent: ttk.Frame) -> None:
        right = ttk.Frame(parent, style="Card.TFrame", padding=14)
        right.grid(row=0, column=2, sticky="nsew", padx=(0, 0))
        right.columnconfigure(0, weight=1)
        right.rowconfigure(2, weight=1)

        self._player_card(right, row=0, title="Игрок 1", avatar="♟", nickname="Белые", flag="RU", elo="1842", timer="10:00")
        self._move_history(right, row=1)
        self._move_navigation(right, row=2)
        self._player_card(right, row=3, title="Игрок 2", avatar="♚", nickname="Черные", flag="—", elo="1815", timer="10:00")

        bottom = ttk.Frame(right, style="Card.TFrame")
        bottom.grid(row=4, column=0, sticky="ew", pady=(12, 0))
        bottom.columnconfigure(0, weight=1)
        bottom.columnconfigure(1, weight=1)

        eval_card = ttk.LabelFrame(bottom, text="Оценка позиции", style="Card.TLabelframe", padding=8)
        eval_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        eval_card.columnconfigure(0, weight=1)
        ttk.Label(eval_card, textvariable=self.evaluation_text, style="Title.TLabel").grid(row=0, column=0, sticky="w")
        self.eval_canvas = tk.Canvas(eval_card, height=72, background="#151922", highlightthickness=0)
        self.eval_canvas.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self.eval_canvas.bind("<Configure>", lambda _event: self._draw_eval_graph())

        advice_card = ttk.LabelFrame(bottom, text="Шахматный совет", style="Card.TLabelframe", padding=8)
        advice_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        ttk.Label(advice_card, text="♞", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(advice_card, textvariable=self.advice_text, style="Subtle.TLabel", wraplength=210, justify=tk.LEFT).grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Label(advice_card, textvariable=self.best_move_text, style="BestMove.TLabel", wraplength=210).grid(row=2, column=0, sticky="w", pady=(6, 0))
        ttk.Label(advice_card, textvariable=self.status_text, style="Subtle.TLabel", wraplength=210).grid(row=3, column=0, sticky="w", pady=(4, 0))

        settings = ttk.LabelFrame(right, text="Оформление и звук", style="Card.TLabelframe", padding=8)
        settings.grid(row=5, column=0, sticky="ew", pady=(12, 0))
        settings.columnconfigure(1, weight=1)
        settings.columnconfigure(3, weight=1)
        ttk.Label(settings, text="Доска:", style="Subtle.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Combobox(settings, textvariable=self.board_theme, values=["Зелёная", "Тёмная", "Классическая", "Деревянная", "Синяя", "Чёрно-белая"], state="readonly", width=14).grid(row=0, column=1, sticky="ew", padx=8)
        ttk.Label(settings, text="Фигуры:", style="Subtle.TLabel").grid(row=0, column=2, sticky="w")
        ttk.Combobox(settings, textvariable=self.piece_theme, values=["Объёмные", "Минималистичные", "Классические", "Простые", "Цветные"], state="readonly", width=14).grid(row=0, column=3, sticky="ew", padx=8)
        ttk.Checkbutton(settings, text="Звуки", variable=self.sound_enabled).grid(row=1, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Checkbutton(settings, text="Подсветить взятие фигур", variable=self.highlight_hanging).grid(row=2, column=0, columnspan=4, sticky="w", pady=(6, 0))

        history_button = self._button(right, "История матчей", lambda: self._set_section("История матчей"), style="Nav.TButton")
        history_button.grid(row=6, column=0, sticky="ew", pady=(8, 0))

        self.log = scrolledtext.ScrolledText(
            right,
            height=4,
            wrap=tk.WORD,
            background="#151922",
            foreground="#e5e7eb",
            insertbackground="#f8fafc",
            selectbackground="#22c55e",
            relief=tk.FLAT,
            borderwidth=0,
            font=("Cascadia Code", 9),
            padx=8,
            pady=8,
        )
        self.log.grid(row=7, column=0, sticky="nsew", pady=(8, 0))
        self.log.insert(tk.END, "Готово. Доступны анализ, задачи, турниры, друзья, история матчей и настройки.\\n")
        self.log.configure(state=tk.DISABLED)

    def _player_card(self, parent: ttk.Frame, row: int, title: str, avatar: str, nickname: str, flag: str, elo: str, timer: str) -> None:
        card = ttk.Frame(parent, style="Player.TFrame", padding=10)
        card.grid(row=row, column=0, sticky="ew", pady=(0, 10))
        card.columnconfigure(1, weight=1)
        ttk.Label(card, text=avatar, style="Avatar.TLabel").grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, 10))
        ttk.Label(card, text=nickname, style="PlayerName.TLabel").grid(row=0, column=1, sticky="w")
        ttk.Label(card, text=f"{title} · {flag} · ELO {elo}", style="Subtle.TLabel").grid(row=1, column=1, sticky="w")
        ttk.Label(card, text=timer, style="Timer.TLabel").grid(row=0, column=2, rowspan=2, sticky="e")

    def _move_history(self, parent: ttk.Frame, row: int) -> None:
        box = ttk.LabelFrame(parent, text="История ходов", style="Card.TLabelframe", padding=8)
        box.grid(row=row, column=0, sticky="nsew", pady=(0, 10))
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        self.move_history = tk.Text(
            box,
            height=8,
            wrap=tk.NONE,
            background="#151922",
            foreground="#e5e7eb",
            relief=tk.FLAT,
            borderwidth=0,
            font=("Cascadia Code", 9),
            padx=8,
            pady=8,
        )
        self.move_history.grid(row=0, column=0, sticky="nsew")
        self.move_history.configure(state=tk.DISABLED)

    def _move_navigation(self, parent: ttk.Frame, row: int) -> None:
        nav = ttk.Frame(parent, style="Card.TFrame")
        nav.grid(row=row, column=0, sticky="ew", pady=(0, 10))
        for column in range(4):
            nav.columnconfigure(column, weight=1)
        self._button(nav, "⏮ Первый ход", self._first_move).grid(row=0, column=0, sticky="ew", padx=2)
        self._button(nav, "← Предыдущий ход", self._previous_move).grid(row=0, column=1, sticky="ew", padx=2)
        self._button(nav, "→ Следующий ход", self._next_move).grid(row=0, column=2, sticky="ew", padx=2)
        self._button(nav, "⏭ Последний ход", self._last_move).grid(row=0, column=3, sticky="ew", padx=2)
        self._button(nav, "Просмотр партии с оценкой", self._review_game, style="Accent.TButton").grid(row=1, column=0, columnspan=4, sticky="ew", padx=2, pady=(4, 0))

    def _set_section(self, section: str) -> None:
        self.active_section.set(section)
        self._append_log(f"Раздел: {section}.")

        if section == "Быстрая игра":
            self.game_mode.set("Быстрая игра")
            self._start_quick_bot_game()
        elif section == "Анализ":
            self.game_mode.set("Анализ партий")
            self.suggest_current()
        elif section == "Задачи":
            self._start_puzzle()
        elif section == "История матчей":
            self._append_log(f"Офлайн-история матчей: {len(self.match_history)}. Файл: {self.match_history_path}.")
            for item in self.match_history[-5:]:
                self._append_log(str(item))
        elif section == "Настройки":
            self._append_log("Настройки: Stockfish, подсказки, звук, доска, фигуры и уровень ИИ.")
            self._open_settings()
        elif section == "Друзья":
            self._append_log("Офлайн-режим: локальный профиль и локальная история; сетевых друзей нет.")
        elif section == "Турниры":
            self._append_log("Турниры: используйте «Быстрая игра» и «История матчей».")

    def _open_settings(self) -> None:
        """Open a complete settings window with interface and chess options."""
        window = tk.Toplevel(self.root)
        window.title("Настройки — Chess")
        window.configure(bg="#09090b")
        window.geometry("760x850")
        window.minsize(680, 720)
        window.transient(self.root)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(0, weight=1)
        try:
            window.attributes("-alpha", 0.98 if self.glass_transparency.get() else 1.0)
        except tk.TclError:
            pass

        frame = ttk.Frame(window, style="Card.TFrame", padding=18)
        frame.grid(row=0, column=0, sticky="nsew", padx=14, pady=14)
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text="Настройки", style="Title.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(frame, text="Внешний вид и поведение шахматного помощника", style="Subtle.TLabel").grid(row=1, column=0, columnspan=3, sticky="w", pady=(3, 16))

        appearance = ttk.LabelFrame(frame, text="Интерфейс · Mono Glass", style="Card.TLabelframe", padding=12)
        appearance.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(0, 12))
        appearance.columnconfigure(1, weight=1)
        ttk.Label(appearance, text="Стиль", style="Subtle.TLabel").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Label(appearance, text="Монохромное стекло", style="BestMove.TLabel").grid(row=0, column=1, sticky="w", padx=8)
        ttk.Checkbutton(appearance, text="Полупрозрачное окно", variable=self.glass_transparency, command=self._set_window_transparency).grid(row=1, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Checkbutton(appearance, text="Компактные панели", variable=self.compact_panels, command=self._set_interface_density).grid(row=2, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Label(appearance, text="Плотность", style="Subtle.TLabel").grid(row=3, column=0, sticky="w", pady=4)
        density = ttk.Combobox(appearance, textvariable=self.interface_density, values=["Компактная", "Обычная", "Свободная"], state="readonly", width=18)
        density.grid(row=3, column=1, sticky="w", padx=8, pady=4)
        density.bind("<<ComboboxSelected>>", lambda _event: self._set_interface_density())

        gameplay = ttk.LabelFrame(frame, text="Игровой процесс", style="Card.TLabelframe", padding=12)
        gameplay.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(0, 12))
        ttk.Checkbutton(gameplay, text="Подсказки лучшего хода", variable=self.hints_enabled).grid(row=0, column=0, sticky="w", pady=3)
        ttk.Checkbutton(gameplay, text="Использовать Stockfish", variable=self.stockfish_enabled).grid(row=1, column=0, sticky="w", pady=3)
        ttk.Checkbutton(gameplay, text="Автоход компьютера", variable=self.auto_bot_move).grid(row=2, column=0, sticky="w", pady=3)
        ttk.Checkbutton(gameplay, text="Показывать оценку позиции", variable=self.show_eval).grid(row=3, column=0, sticky="w", pady=3)
        ttk.Checkbutton(gameplay, text="Подсвечивать доступные взятия", variable=self.highlight_hanging).grid(row=4, column=0, sticky="w", pady=3)
        ttk.Checkbutton(gameplay, text="Звуки ходов", variable=self.sound_enabled).grid(row=5, column=0, sticky="w", pady=3)
        ttk.Checkbutton(gameplay, text="Перевернуть доску (чёрные снизу)", variable=self.board_flipped, command=self._draw_board).grid(row=6, column=0, sticky="w", pady=3)

        engine = ttk.LabelFrame(frame, text="Движок и анализ", style="Card.TLabelframe", padding=12)
        engine.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(0, 12))
        engine.columnconfigure(1, weight=1)
        ttk.Label(engine, text="Stockfish EXE", style="Subtle.TLabel").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(engine, textvariable=self.stockfish_path).grid(row=0, column=1, sticky="ew", padx=8, pady=4)
        self._button(engine, "Обзор", self._choose_stockfish).grid(row=0, column=2, pady=4)
        ttk.Label(engine, text="Глубина", style="Subtle.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Scale(engine, from_=1, to=30, orient=tk.HORIZONTAL, variable=self.depth).grid(row=1, column=1, sticky="ew", padx=8, pady=4)
        ttk.Label(engine, text="Время анализа", style="Subtle.TLabel").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Scale(engine, from_=0.01, to=2.0, orient=tk.HORIZONTAL, variable=self.time_limit).grid(row=2, column=1, sticky="ew", padx=8, pady=4)
        ttk.Label(engine, text="Уровень ИИ", style="Subtle.TLabel").grid(row=3, column=0, sticky="w", pady=4)
        ttk.Scale(engine, from_=1, to=20, orient=tk.HORIZONTAL, variable=self.ai_level, command=lambda _value: self._apply_ai_level()).grid(row=3, column=1, sticky="ew", padx=8, pady=4)
        self._button(engine, "Проверить Stockfish", self._check_stockfish, style="Accent.TButton").grid(row=4, column=0, columnspan=3, sticky="ew", pady=(8, 0))

        board = ttk.LabelFrame(frame, text="Оформление доски", style="Card.TLabelframe", padding=12)
        board.grid(row=5, column=0, columnspan=3, sticky="ew")
        board.columnconfigure(1, weight=1)
        ttk.Label(board, text="Цвет клеток", style="Subtle.TLabel").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Combobox(board, textvariable=self.board_theme, values=["Зелёная", "Тёмная", "Классическая", "Деревянная", "Синяя", "Чёрно-белая"], state="readonly").grid(row=0, column=1, sticky="ew", padx=8, pady=4)
        ttk.Label(board, text="Стиль фигур", style="Subtle.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Combobox(board, textvariable=self.piece_theme, values=["Объёмные", "Минималистичные", "Классические", "Простые", "Цветные"], state="readonly").grid(row=1, column=1, sticky="ew", padx=8, pady=4)

        footer = ttk.Frame(frame, style="Card.TFrame")
        footer.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(14, 0))
        footer.columnconfigure(0, weight=1)
        self._button(footer, "Готово", window.destroy, style="Accent.TButton").grid(row=0, column=0, sticky="ew")

    def _set_window_transparency(self) -> None:
        try:
            alpha = 0.97 if self.glass_transparency.get() else 1.0
            self.root.attributes("-alpha", alpha)
        except tk.TclError:
            self._set_status("Прозрачность не поддерживается этой системой.")

    def _set_interface_density(self) -> None:
        compact = self.compact_panels.get() or self.interface_density.get() == "Компактная"
        self.root.tk.call("tk", "scaling", 0.9 if compact else 1.0 if self.interface_density.get() == "Обычная" else 1.08)
        self._set_status("Плотность интерфейса обновлена.")

    def _check_stockfish(self) -> None:
        engine_path = self.stockfish_path.get().strip() or None
        if not self.stockfish_enabled.get():
            messagebox.showinfo("Stockfish", "Stockfish выключен. Используется встроенная эвристика.")
            return

        from chess_assistant import BestMoveEngine

        found = BestMoveEngine(engine_path=engine_path)._find_engine()
        if found:
            messagebox.showinfo("Stockfish", f"Stockfish найден:\n{found}")
        else:
            messagebox.showerror("Stockfish", "Stockfish не найден. Укажите путь к stockfish.exe.")

    def _apply_game_mode(self) -> None:
        mode = self.game_mode.get()
        self._append_log(f"Режим: {mode}.")
        if mode in {"Быстрая игра", "Игра с компьютером", "Быстрая игра с ботом"}:
            self.quick_bot.set(True)
            self._start_quick_bot_game()
        elif mode == "Решение задач":
            self.quick_bot.set(False)
            self._start_puzzle()
        else:
            self.quick_bot.set(False)

    def _apply_ai_level(self) -> None:
        level = max(1, int(self.ai_level.get()))
        self.depth.set(level)
        self.time_limit.set(max(0.05, min(1.0, level * 0.05)))
        if hasattr(self, "ai_level_label"):
            self.ai_level_label.config(text=str(level))
        self._set_status(f"Уровень ИИ: {level}.")

    def _start_quick_bot_game(self) -> None:
        self.quick_bot.set(True)
        self.user_color = chess.WHITE
        self.assistant.reset()
        self.current_suggestion = None
        self.future_moves.clear()
        self.last_move = None
        self.evaluation_history = [0.0]
        # Do not write game_mode here: its trace callback starts this method.
        self.active_section.set("Быстрая игра")
        self._refresh_board()
        self._append_log("Быстрая игра с ботом: вы играете белыми, бот играет чёрными.")
        self._set_status("Быстрая игра с ботом.")
        self._play_sound("start")

    def _bot_move(self) -> None:
        if not self.quick_bot.get() or not self.auto_bot_move.get():
            return
        board = self.assistant.board
        if board.is_game_over(claim_draw=True) or board.turn == self.user_color:
            return
        if self.busy:
            # Wait for the player's hint/screen analysis to finish instead of
            # silently skipping the computer's turn.
            self.root.after(180, self._bot_move)
            return

        fen = self.assistant.fen()
        depth = max(1, int(self.ai_level.get()))
        engine_path = self.stockfish_path.get().strip() or None
        self.busy = True
        self._set_status("Компьютер думает...")
        threading.Thread(
            target=self._bot_worker,
            args=(fen, depth, engine_path),
            daemon=True,
        ).start()

    def _bot_worker(self, fen: str, depth: int, engine_path: Optional[str]) -> None:
        try:
            board = _board_from_fen(fen)
            suggestion = ChessAssistant(board).suggest_perfect(
                depth=depth, time_limit=0.5, engine_path=engine_path
            )
            self.queue.put(("bot_move", (fen, suggestion)))
        except Exception as exc:  # pragma: no cover - GUI safety
            self.queue.put(("error", f"Ошибка хода компьютера: {exc}"))

    def _apply_bot_result(self, payload: object) -> None:
        self.busy = False
        if not isinstance(payload, tuple) or len(payload) != 2:
            self._set_status("Не удалось получить ход компьютера.")
            return
        fen, suggestion = payload
        # Ignore a late result if the user changed the position meanwhile.
        if self.assistant.fen() != fen:
            self._set_status("Позиция изменилась — ход компьютера отменён.")
            return
        if not isinstance(suggestion, Suggestion):
            self._set_status("Компьютер не нашёл легального хода.")
            self._finish_game_if_over(mode="Игра с компьютером", record_match=True)
            return
        move = suggestion.move
        try:
            self.assistant.apply_move(move.uci())
        except ValueError:
            self._set_status("Ход компьютера больше не подходит к позиции.")
            return
        self.current_suggestion = None
        self.future_moves.clear()
        self.last_move = move
        self._refresh_board()
        self._append_log(f"Бот: {suggestion.san} ({move.uci()}).")
        self._play_sound("move")
        self._set_status("Ваш ход.")
        if self.assistant.board.is_game_over(claim_draw=True):
            self._finish_game_if_over(mode="Игра с компьютером", record_match=True)

    def _start_puzzle(self) -> None:
        self.quick_bot.set(False)
        # The selected mode is already stored by the combobox trace callback.
        self.active_section.set("Задачи")
        puzzle = PUZZLES[self.puzzle_index % len(PUZZLES)]
        self.puzzle_solution = puzzle["solution"]
        self.assistant.set_fen(puzzle["fen"])
        self.current_suggestion = None
        self.future_moves.clear()
        self.last_move = None
        self._refresh_board()
        self._append_log(f"{puzzle['title']}. {puzzle['hint']} Решение проверяется автоматически.")
        self._set_status(puzzle["title"])

    def _next_puzzle(self) -> None:
        self.puzzle_index = (self.puzzle_index + 1) % len(PUZZLES)
        self._start_puzzle()

    def _check_puzzle_solution(self, move: chess.Move) -> None:
        if self.puzzle_solution is None:
            return
        if move.uci() == self.puzzle_solution or self.assistant.board.is_checkmate():
            self._append_log("Задача решена.")
            self._set_status("Задача решена.")
            self._play_sound("start")
        else:
            self._append_log("Не решено. Попробуйте другой ход.")

    def _flip_board(self) -> None:
        self.board_flipped.set(not self.board_flipped.get())
        self._draw_board()

    def _toggle_placement_mode(self) -> None:
        """Включить/выключить ручную расстановку позиций на доске."""
        self.placement_mode.set(not self.placement_mode.get())
        if self.placement_mode.get():
            self._set_status("Редактирование позиции: кликните на клетку (левая — поставить/убрать).")
        else:
            self._set_status("Редактирование позиции выключено.")
        self._draw_board()

    def _handle_placement_click(self, square: int) -> None:
        """Поставить/убрать фигуру на клетке в режиме расстановки."""
        self.right_highlights = set()
        self.right_arrows = []
        self.right_drag_from = None
        self.right_drag_to = None

        board = self.assistant.board
        piece = board.piece_at(square)
        if piece is not None:
            board.remove_piece_at(square)
            self._append_log(f"Убрана фигура с {chess.square_name(square)}.")
        else:
            ans = simpledialog.askstring(
                "Расстановка позиции",
                "Фигура (P,N,B,R,Q,K,p,n,b,r,q,k):",
                initialvalue=self.placement_piece.get(),
                parent=self.root,
            )
            if ans:
                symbol = ans.strip()
                self.placement_piece.set(symbol)
                try:
                    board.set_piece_at(square, chess.Piece.from_symbol(symbol))
                    self._append_log(f"Поставлена {symbol} на {chess.square_name(square)}.")
                except ValueError:
                    messagebox.showerror("Ошибка", "Неверный символ фигуры.")
                    return

        self.current_suggestion = None
        self.last_move = None
        self.future_moves.clear()
        self._refresh_board()
        self._play_sound("move")

    def _apply_board_theme(self) -> None:
        theme = self.board_theme.get()
        if theme == "Тёмная":
            self.board_light = "#8b8f98"
            self.board_dark = "#3f4652"
        elif theme == "Классическая":
            self.board_light = "#f0d9b5"
            self.board_dark = "#b58863"
        elif theme == "Зелёная":
            self.board_light = "#f2ead8"
            self.board_dark = "#769656"
        elif theme == "Деревянная":
            self.board_light = "#deb887"
            self.board_dark = "#a0522d"
        elif theme == "Синяя":
            self.board_light = "#a0c4ff"
            self.board_dark = "#1e3a8a"
        elif theme == "Чёрно-белая":
            self.board_light = "#ffffff"
            self.board_dark = "#404040"
        else:
            self.board_light = LIGHT_SQUARE
            self.board_dark = DARK_SQUARE
        self._draw_board()

    def _apply_piece_theme(self) -> None:
        self._reload_piece_images()
        self._draw_board()

    def _play_sound(self, kind: str = "move") -> None:
        if not self.sound_enabled.get():
            return

        try:
            if sys.platform == "win32":
                import winsound

                if kind == "move":
                    wood_sound = _ensure_wood_move_sound()
                    if wood_sound:
                        winsound.PlaySound(
                            wood_sound,
                            winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
                        )
                    else:
                        winsound.Beep(520, 45)
                elif kind == "capture":
                    winsound.Beep(880, 55)
                    winsound.Beep(420, 70)
                else:
                    freq = {"start": 980, "clear": 420}.get(kind, 760)
                    winsound.Beep(freq, 70)
            else:
                self.root.bell()
        except Exception:
            try:
                self.root.bell()
            except tk.TclError:
                pass

    def _append_match_history(self, mode: str, result: str) -> None:
        item = {
            "mode": mode,
            "result": result,
            "fen": self.assistant.fen(),
            "pgn": self.assistant.pgn(),
            "white": self.local_profile_name.get(),
            "black": "Бот" if self.quick_bot.get() else "Черные",
        }
        self.match_history.append(item)
        self._save_match_history()
        self._append_log(f"Матч сохранен офлайн: {result}.")

    def _load_match_history(self) -> list[dict[str, object]]:
        try:
            if self.match_history_path.exists():
                data = json.loads(self.match_history_path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return [x for x in data if isinstance(x, dict)]
        except (OSError, json.JSONDecodeError):
            pass
        return []

    def _save_match_history(self) -> None:
        try:
            self.match_history_path.write_text(json.dumps(self.match_history, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _finish_game_if_over(self, mode: Optional[str] = None, record_match: bool = True) -> None:
        if not self.assistant.board.is_game_over(claim_draw=True):
            return

        if record_match:
            self._append_match_history(mode or self.game_mode.get(), self.assistant.board.result())
        self._review_game()
        self._show_game_end()

    def _show_game_end(self) -> None:
        """Popup shown after checkmate or draw, with game review entry."""

        board = self.assistant.board
        result = board.result(claim_draw=True)
        if board.is_checkmate():
            title = "Мат"
            winner = "Белые" if board.turn == chess.BLACK else "Черные"
            message = f"Мат. Победили {winner}.\nРезультат: {result}"
        else:
            title = "Ничья"
            if board.is_stalemate():
                reason = "пат"
            elif board.is_insufficient_material():
                reason = "недостаточно материала"
            elif board.is_seventyfive_moves():
                reason = "правило 75 ходов"
            elif board.is_fivefold_repetition():
                reason = "пятикратное повторение"
            elif board.can_claim_draw():
                reason = "можно запросить ничью"
            else:
                reason = "ничья"
            message = f"Ничья: {reason}.\nРезультат: {result}"

        existing = getattr(self, "game_end_window", None)
        if existing is not None:
            try:
                existing.destroy()
            except tk.TclError:
                pass

        window = tk.Toplevel(self.root)
        self.game_end_window = window
        window.title(title)
        window.configure(bg="#0d0d0f")
        window.geometry("460x240")
        window.transient(self.root)
        window.attributes("-topmost", True)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(0, weight=1)

        frame = ttk.Frame(window, style="Card.TFrame", padding=18)
        frame.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)
        frame.columnconfigure(0, weight=1)
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text=title, style="Title.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(frame, text=message, style="Subtle.TLabel", justify=tk.LEFT).grid(row=1, column=0, columnspan=2, sticky="w", pady=(12, 12))
        self._button(frame, "Просмотр партии", window.destroy, style="Accent.TButton").grid(row=2, column=0, sticky="ew", padx=4)
        # The review has already been printed; this button returns to the board.
        self._button(frame, "Закрыть", window.destroy).grid(row=2, column=1, sticky="ew", padx=4)
        self._button(frame, "Новая партия", self._start_after_game_end, style="Accent.TButton").grid(row=3, column=0, columnspan=2, sticky="ew", padx=4, pady=(8, 0))

    def _start_after_game_end(self) -> None:
        if hasattr(self, "game_end_window"):
            try:
                self.game_end_window.destroy()
            except tk.TclError:
                pass
        self.set_start_position()

    def _stockfish_cp(self, board: chess.Board, depth: int = 10, time_limit: float = 0.05) -> Optional[int]:
        """Return centipawn evaluation from White's perspective using Stockfish, or None."""
        engine_path = self.stockfish_path.get().strip() or None
        if not self.stockfish_enabled.get() or not engine_path:
            return None
        engine = None
        try:
            import subprocess
            creationflags = 0
            if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
                creationflags = subprocess.CREATE_NO_WINDOW
            engine = chess.engine.SimpleEngine.popen_uci(engine_path, creationflags=creationflags)
            info = engine.analyse(board, chess.engine.Limit(depth=max(1, depth), time=max(0.01, time_limit)))
            score = info.get("score")
            if score is None or score.relative is None:
                return None
            value = score.relative.score(mate_score=100000)
            if value is None:
                return None
            return int(value if board.turn == chess.WHITE else -value)
        except (OSError, ValueError, chess.engine.EngineError):
            return None
        finally:
            if engine is not None:
                try:
                    engine.quit()
                except chess.engine.EngineError:
                    pass

    def _evaluate_last_move(self, move: chess.Move, board_before: chess.Board) -> None:
        """Store Chess.com-style verdict + score badge for the just-played move."""

        before_eval = self._stockfish_cp(board_before)
        if before_eval is None:
            before_eval = _white_score(board_before)
        san = board_before.san(move)
        after_board = self.assistant.board
        after_eval = self._stockfish_cp(after_board)
        if after_eval is None:
            after_eval = _white_score(after_board)
        delta = after_eval - before_eval
        verdict = _move_verdict(
            delta,
            board_before.turn,
            checkmate=after_board.is_checkmate(),
            check=after_board.is_check(),
            is_capture=board_before.is_capture(move),
        )

        # Если после хода наша фигура висит (противник может взять без размена) — это зевок,
        # если это не мат в один ход.
        if not after_board.is_checkmate() and self._has_hanging_piece(after_board, board_before.turn):
            verdict = "Зевок"

        self.last_move_verdict = verdict
        score = after_eval / 100.0
        good_delta = delta if board_before.turn == chess.WHITE else -delta
        self.last_move_score_text = f"{good_delta / 100:+.2f}"
        if self.show_eval.get():
            self.advice_text.set(f"{san}: {verdict}. Оценка {score:+.2f}; Δ {good_delta / 100:+.2f}.")
        else:
            self.advice_text.set(f"{san}: {verdict}.")

    def _review_game(self) -> None:
        """Show per-move evaluation and allow stepping through the game."""

        moves = list(self.assistant.board.move_stack)
        if not moves:
            self._append_log("Просмотр партии: ходов пока нет.")
            return

        board = chess.Board()
        start_eval = self._stockfish_cp(board)
        if start_eval is None:
            start_eval = _white_score(board)
        self._append_log("=== Просмотр партии с оценкой ходов ===")
        self._append_log(f"Старт: {start_eval / 100:+.2f}")

        for index, move in enumerate(moves, start=1):
            before = board.copy(stack=False)
            san = board.san(move)
            before_eval = self._stockfish_cp(before)
            if before_eval is None:
                before_eval = _white_score(before)
            board.push(move)
            after_eval = self._stockfish_cp(board)
            if after_eval is None:
                after_eval = _white_score(board)
            delta = after_eval - before_eval
            side = "Белые" if before.turn == chess.WHITE else "Черные"
            verdict = _move_verdict(
                delta,
                before.turn,
                checkmate=board.is_checkmate(),
                check=board.is_check(),
            )
            self._append_log(
                f"{index}. {side} {san} ({move.uci()}) | "
                f"оценка {after_eval / 100:+.2f} | Δ {delta / 100:+.2f} | {verdict}"
            )

        self._append_log("Используйте «Первый/Предыдущий/Следующий/Последний ход» для просмотра.")

    def _apply_modern_style(self) -> None:
        """Monochrome glass-inspired theme with restrained contrast."""
        style = ttk.Style(self.root)
        style.theme_use("clam")
        base_bg, panel_bg, raised_bg = "#09090b", "#151518", "#1c1c20"
        input_bg, text_fg, muted_fg, border = "#101013", "#f4f4f5", "#a1a1aa", "#303036"
        accent = "#f4f4f5"
        style.configure(".", background=base_bg, foreground=text_fg, font=("Segoe UI", 10))
        style.configure("TFrame", background=base_bg)
        style.configure("Card.TFrame", background=panel_bg, relief=tk.FLAT)
        style.configure("Sidebar.TFrame", background="#111114", relief=tk.FLAT)
        style.configure("Player.TFrame", background=raised_bg, relief=tk.FLAT)
        style.configure("Premium.TFrame", background=raised_bg, relief=tk.FLAT)
        style.configure("TLabel", background=base_bg, foreground=text_fg)
        style.configure("Title.TLabel", background=panel_bg, foreground="#fafafa", font=("Segoe UI Semibold", 16))
        style.configure("Subtle.TLabel", background=panel_bg, foreground=muted_fg, font=("Segoe UI", 9))
        style.configure("BestMove.TLabel", background=panel_bg, foreground=accent, font=("Segoe UI Semibold", 11))
        style.configure("Logo.TLabel", background="#111114", foreground=accent, font=("Segoe UI Semibold", 20))
        style.configure("PremiumTitle.TLabel", background=raised_bg, foreground=accent, font=("Segoe UI Semibold", 11))
        style.configure("PlayerName.TLabel", background=raised_bg, foreground="#ffffff", font=("Segoe UI Semibold", 11))
        style.configure("Avatar.TLabel", background=raised_bg, foreground=accent, font=("Segoe UI", 24))
        style.configure("Timer.TLabel", background=raised_bg, foreground=accent, font=("Cascadia Code", 13, "bold"))
        style.configure("Card.TLabelframe", background=panel_bg, foreground=accent, bordercolor=border, lightcolor=border, darkcolor=border, relief=tk.FLAT)
        style.configure("Card.TLabelframe.Label", background=panel_bg, foreground=accent, font=("Segoe UI Semibold", 10))
        style.configure("TEntry", fieldbackground=input_bg, foreground="#ffffff", insertcolor="#ffffff", bordercolor=border, lightcolor=border, darkcolor=border, padding=7)
        style.configure("TCheckbutton", background=panel_bg, foreground=text_fg, indicatorcolor=input_bg, padding=5)
        style.map("TCheckbutton", background=[("active", panel_bg)], foreground=[("active", "#ffffff")], indicatorcolor=[("selected", accent), ("active", accent)])
        style.configure("TCombobox", fieldbackground=input_bg, background=raised_bg, foreground=text_fg, arrowcolor=text_fg, bordercolor=border, lightcolor=border, darkcolor=border, padding=6)
        style.map("TCombobox", fieldbackground=[("readonly", input_bg)], background=[("readonly", raised_bg)], foreground=[("readonly", text_fg)])
        style.configure("TScale", background=panel_bg, troughcolor=border, sliderlength=18)
        style.configure("TButton", background=raised_bg, foreground="#f4f4f5", borderwidth=0, padding=(11, 8), font=("Segoe UI", 9, "bold"))
        style.map("TButton", background=[("active", "#29292f"), ("pressed", "#e4e4e7"), ("disabled", raised_bg)], foreground=[("disabled", muted_fg), ("pressed", "#09090b")])
        style.configure("Nav.TButton", background="#111114", foreground=muted_fg, anchor="w", padding=(13, 10))
        style.map("Nav.TButton", background=[("active", "#222227"), ("pressed", "#e4e4e7")], foreground=[("active", text_fg), ("pressed", "#09090b")])
        style.configure("NavActive.TButton", background="#29292f", foreground=accent, anchor="w", padding=(13, 10))
        style.map("NavActive.TButton", background=[("active", "#33333a"), ("pressed", "#e4e4e7")], foreground=[("active", accent), ("pressed", "#09090b")])
        style.configure("Accent.TButton", background="#eeeeef", foreground="#09090b")
        style.map("Accent.TButton", background=[("active", "#d4d4d8"), ("pressed", "#ffffff")], foreground=[("active", "#09090b"), ("pressed", "#000000")])
        style.configure("Danger.TButton", background="#29292f", foreground="#ffffff")
        style.map("Danger.TButton", background=[("active", "#3a3a42"), ("pressed", "#e4e4e7")], foreground=[("active", "#ffffff"), ("pressed", "#09090b")])
        style.configure("TScrollbar", background="#29292f", troughcolor=input_bg, bordercolor=border, arrowcolor=text_fg)

    def _button(
        self,
        parent: tk.Widget,
        text: str,
        command,
        width: Optional[int] = None,
        style: Optional[str] = None,
    ) -> RoundedButton:
        return RoundedButton(
            parent,
            text=text,
            command=command,
            style=style,
            width=width * 8 if width is not None else None,
        )

    def analyze_screen(self) -> None:
        if self.busy:
            self._set_status("Уже выполняется анализ...")
            return

        try:
            region = self._region()
            screenshot_path = Path(self.screenshot_path.get()).expanduser().resolve()
            templates_dir = self.templates_dir.get().strip() or None
            stockfish_path = self.stockfish_path.get().strip() or None
            depth = max(1, int(self.depth.get()))
            time_limit = max(0.01, float(self.time_limit.get()))
            use_ocr = bool(self.use_ocr.get())
            # Do not use the always-filled FEN display as a manual override.
            manual_fen = self.screen_fen_override.get().strip()
        except ValueError as exc:
            messagebox.showerror("Ошибка параметров", str(exc))
            return

        self.busy = True
        self._set_status("Снимаю экран и ищу лучший ход...")
        self._append_log("Запущен анализ экрана.")

        worker = threading.Thread(
            target=self._worker,
            args=(
                region,
                screenshot_path,
                templates_dir,
                stockfish_path,
                depth,
                time_limit,
                use_ocr,
                manual_fen,
            ),
            daemon=True,
        )
        worker.start()

    def suggest_current(self) -> None:
        if not self.hints_enabled.get():
            self.current_suggestion = None
            self._draw_board()
            self._set_status("Подсказки выключены в настройках.")
            return
        if self.busy:
            self._set_status("Уже выполняется анализ...")
            return

        try:
            fen = self.assistant.fen()
            depth = max(1, int(self.depth.get()))
            time_limit = max(0.01, float(self.time_limit.get()))
            stockfish_path = self.stockfish_path.get().strip() or None
        except ValueError as exc:
            messagebox.showerror("Ошибка", str(exc))
            return

        self.busy = True
        self._set_status("Быстрый поиск лучшего хода...")
        worker = threading.Thread(
            target=self._suggest_worker,
            args=(fen, depth, time_limit, stockfish_path),
            daemon=True,
        )
        worker.start()

    def apply_best_move(self) -> None:
        if self.current_suggestion is None:
            return
        move = self.current_suggestion.move
        board_before = self.assistant.board.copy(stack=True)
        try:
            self.assistant.apply_move(move.uci())
        except ValueError:
            return
        self.current_suggestion = None
        self.future_moves.clear()
        self.last_move = move
        self._evaluate_last_move(move, board_before)
        self._refresh_board()
        self._append_log(f"Применен лучший ход {move.uci()}.")
        self._play_sound("move")

    def apply_move(self) -> None:
        text = self.move_entry.get().strip()
        if not text:
            return
        board_before = self.assistant.board.copy(stack=True)
        try:
            move = self.assistant.apply_move(text)
        except ValueError:
            return
        self.current_suggestion = None
        self.future_moves.clear()
        self.last_move = move
        self._evaluate_last_move(move, board_before)
        self.move_entry.delete(0, tk.END)
        self._refresh_board()
        self._append_log(f"Ход: {move.uci()}.")
        self._play_sound("move")
        if self.puzzle_solution is not None:
            self._check_puzzle_solution(move)
        if self.assistant.board.is_game_over(claim_draw=True):
            self._finish_game_if_over(mode=self.game_mode.get(), record_match=True)
        elif self.quick_bot.get():
            self.root.after(120, self._bot_move)

    def apply_fen(self) -> None:
        fen = self.fen_entry.get().strip()
        try:
            self.assistant.set_fen(fen)
        except ValueError as exc:
            messagebox.showerror("Некорректный FEN", str(exc))
            return
        self.current_suggestion = None
        self.future_moves.clear()
        self.last_move = None
        self._refresh_board()
        self._append_log(f"Позиция задана: {self.assistant.fen()}.")

    def set_start_position(self) -> None:
        self.assistant.reset()
        self.current_suggestion = None
        self.future_moves.clear()
        self.last_move = None
        self.evaluation_history = [0.0]
        self._refresh_board()
        self._append_log("Новая партия.")
        self._play_sound("start")

    def clear_board_and_logs(self) -> None:
        """Clear pieces, suggestions and the visible log."""

        board = chess.Board(fen=None)
        board.clear()
        board.turn = chess.WHITE
        board.castling_rights = chess.BB_EMPTY
        board.ep_square = None
        board.halfmove_clock = 0
        board.fullmove_number = 1

        self.assistant.board = board
        self.current_suggestion = None
        self.drag = None
        self.future_moves.clear()
        self.last_move = None
        self.evaluation_history = [0.0]
        self.evaluation_text.set("0.00")
        self.recognition_text.set("Распознавание: —")
        self.best_move_text.set("Лучший ход: —")
        self._set_status("Доска и логи очищены.")
        self._refresh_board()
        self._clear_log()
        self._play_sound("clear")

    def undo(self) -> None:
        try:
            undone = self.assistant.undo()
        except ValueError as exc:
            messagebox.showerror("Ошибка", str(exc))
            return
        self.current_suggestion = None
        self.future_moves.append(undone)
        self.last_move = self.assistant.board.peek() if self.assistant.board.move_stack else None
        self._refresh_board()
        self._append_log(f"Отменен ход {undone.uci()}.")

    def copy_fen(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self.assistant.fen())
        self._set_status("FEN скопирован.")

    def _worker(
        self,
        region: Optional[tuple[int, int, int, int]],
        screenshot_path: Path,
        templates_dir: Optional[str],
        stockfish_path: Optional[str],
        depth: int,
        time_limit: float,
        use_ocr: bool,
        manual_fen: str,
    ) -> None:
        try:
            image = capture_screen(region)
            screenshot_path.parent.mkdir(parents=True, exist_ok=True)
            image.save(screenshot_path)

            board: Optional[chess.Board] = None
            recognition_method = ""

            if manual_fen:
                board = _board_from_fen(manual_fen)
                recognition_method = "FEN вручную"
            elif use_ocr:
                fen = extract_fen_from_text(ocr_image(image))
                if fen is not None:
                    board = _board_from_fen(fen)
                    recognition_method = "FEN через OCR"

            if board is None and templates_dir:
                board = recognize_board(image, templates_dir=templates_dir, board_region=None)
                recognition_method = "шаблоны фигур"

            if board is None:
                raise BoardRecognitionError(
                    "Не удалось автоматически определить позицию. "
                    "Скриншот сохранен. Задайте FEN вручную или укажите папку с шаблонами фигур."
                )

            temp_assistant = ChessAssistant(board)
            suggestion = temp_assistant.suggest_perfect(
                depth=depth,
                time_limit=time_limit,
                engine_path=stockfish_path,
            )

            self.queue.put(
                (
                    "result",
                    {
                        "board": board,
                        "suggestion": suggestion,
                        "screenshot_path": str(screenshot_path),
                        "recognition_method": recognition_method,
                    },
                )
            )
        except (ScreenCaptureError, BoardRecognitionError, ValueError, OSError) as exc:
            self.queue.put(("error", str(exc)))
        except Exception as exc:  # pragma: no cover - GUI safety
            self.queue.put(("error", f"Непредвиденная ошибка: {exc}"))

    def _suggest_worker(
        self,
        fen: str,
        depth: int,
        time_limit: float,
        stockfish_path: Optional[str],
    ) -> None:
        try:
            board = _board_from_fen(fen)
            suggestion = ChessAssistant(board).suggest_perfect(
                depth=depth,
                time_limit=time_limit,
                engine_path=stockfish_path,
            )
            self.queue.put(("suggestion", suggestion))
        except Exception as exc:  # pragma: no cover - GUI safety
            self.queue.put(("error", f"Непредвиденная ошибка: {exc}"))

    def _apply_suggestion(self, suggestion: Optional[Suggestion]) -> None:
        self.current_suggestion = suggestion
        self.busy = False
        self._refresh_board()
        self._append_log(format_suggestion(suggestion))
        self._set_status("Быстрый поиск завершен.")
        if self.quick_bot.get() and self.auto_bot_move.get() and self.assistant.board.turn != self.user_color:
            self.root.after(120, self._bot_move)

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "result":
                    self._apply_result(payload)  # type: ignore[arg-type]
                elif kind == "suggestion":
                    self._apply_suggestion(payload if isinstance(payload, Suggestion) else None)
                elif kind == "bot_move":
                    self._apply_bot_result(payload)
                elif kind == "error":
                    self.busy = False
                    self._set_status(f"Ошибка: {payload}")
                    self._append_log(f"Ошибка: {payload}")
                    if self.auto_refresh.get():
                        self._schedule_auto()
                self.queue.task_done()
        except queue.Empty:
            pass
        except tk.TclError:
            return
        self.poll_after_id = self.root.after(100, self._poll_queue)

    def _apply_result(self, payload: dict) -> None:
        board: chess.Board = payload["board"]
        suggestion: Optional[Suggestion] = payload["suggestion"]
        self.assistant.set_fen(board.fen())
        self.current_suggestion = suggestion
        self.recognition_text.set(f"Распознавание: {payload['recognition_method']}; скриншот: {payload['screenshot_path']}")
        self.busy = False
        self._refresh_board()
        self._append_log(format_suggestion(suggestion))
        self._set_status("Анализ завершен.")
        if self.auto_refresh.get():
            self._schedule_auto()

    def _toggle_auto(self) -> None:
        if self.auto_refresh.get():
            self._schedule_auto()
        elif self.auto_after_id is not None:
            self.root.after_cancel(self.auto_after_id)
            self.auto_after_id = None

    def _schedule_auto(self) -> None:
        if self.auto_after_id is not None:
            self.root.after_cancel(self.auto_after_id)
        try:
            interval = max(300, int(self.auto_interval_ms.get() or 1500))
        except (tk.TclError, ValueError):
            interval = 1500
        self.auto_after_id = self.root.after(interval, self._auto_tick)

    def _auto_tick(self) -> None:
        self.auto_after_id = None
        if self.auto_refresh.get():
            self.analyze_screen()

    def _refresh_board(self) -> None:
        fen = self.assistant.fen()
        if hasattr(self, "fen_output"):
            self.fen_output.config(text="FEN: " + fen)
        if hasattr(self, "fen_entry"):
            self.fen_entry.delete(0, tk.END)
            self.fen_entry.insert(0, fen)
        self.turn_text.set("Ходят: " + ("Белые" if self.assistant.board.turn == chess.WHITE else "Черные"))
        self._refresh_move_history()
        self._update_evaluation()
        self._update_hanging_pieces()
        self._draw_board()

    def _refresh_move_history(self) -> None:
        if not hasattr(self, "move_history"):
            return

        board = chess.Board()
        rows: list[tuple[str, str, str]] = []
        for index, move in enumerate(self.assistant.board.move_stack):
            san = board.san(move)
            board.push(move)
            move_number = index // 2 + 1
            if index % 2 == 0:
                rows.append((str(move_number), san, ""))
            else:
                last = list(rows[-1]) if rows else [str(move_number), "", ""]
                last[2] = san
                rows[-1] = (last[0], last[1], last[2])

        text = "№   Белые      Черные\n"
        text += "\n".join(f"{number:<3} {white:<10} {black}" for number, white, black in rows) if rows else "—"
        self.move_history.configure(state=tk.NORMAL)
        self.move_history.delete("1.0", tk.END)
        self.move_history.insert(tk.END, text)
        self.move_history.configure(state=tk.DISABLED)

    def _update_evaluation(self) -> None:
        try:
            suggestion_score = self.current_suggestion.score if self.current_suggestion else 0
        except AttributeError:
            suggestion_score = 0

        # Suggestion score is centipawns for the side to move. Display a stable
        # white-perspective approximation for the tiny eval graph.
        pawn_advantage = suggestion_score / 100.0
        if self.assistant.board.turn == chess.BLACK:
            pawn_advantage = -pawn_advantage
        self.evaluation_text.set(f"{pawn_advantage:+.2f}")
        self.evaluation_history.append(pawn_advantage)
        self.evaluation_history = self.evaluation_history[-40:]
        self.advice_text.set(
            self.current_suggestion.san + " — лучший найденный ход." if self.current_suggestion else "Сделайте ход или нажмите «Совет»."
        )
        if hasattr(self, "eval_canvas"):
            self._draw_eval_graph()

    def _draw_eval_graph(self) -> None:
        if not hasattr(self, "eval_canvas"):
            return
        canvas = self.eval_canvas
        canvas.delete("all")
        width = max(10, canvas.winfo_width())
        height = max(10, canvas.winfo_height())
        values = self.evaluation_history or [0.0]
        max_abs = max(1.0, max(abs(v) for v in values))
        points = []
        for index, value in enumerate(values):
            x = 4 + (width - 8) * index / max(1, len(values) - 1)
            y = height / 2 - (value / max_abs) * (height / 2 - 8)
            points.extend((x, y))
        canvas.create_line(0, height / 2, width, height / 2, fill="#3f4a5a", dash=(3, 3))
        if len(points) >= 4:
            canvas.create_line(*points, fill="#22c55e", width=2, smooth=True)
        elif points:
            canvas.create_oval(points[0] - 2, points[1] - 2, points[0] + 2, points[1] + 2, fill="#22c55e", outline="")

    def _first_move(self) -> None:
        popped: list[chess.Move] = []
        while self.assistant.board.move_stack:
            popped.append(self.assistant.board.pop())
        popped.reverse()
        self.future_moves = popped + self.future_moves
        self.current_suggestion = None
        self.last_move = None
        self._refresh_board()

    def _previous_move(self) -> None:
        if not self.assistant.board.move_stack:
            return
        move = self.assistant.board.pop()
        self.future_moves.append(move)
        self.current_suggestion = None
        self.last_move = self.assistant.board.peek() if self.assistant.board.move_stack else None
        self._refresh_board()

    def _next_move(self) -> None:
        if not self.future_moves:
            return
        move = self.future_moves.pop()
        self.assistant.board.push(move)
        self.current_suggestion = None
        self.last_move = move
        self._refresh_board()

    def _last_move(self) -> None:
        while self.future_moves:
            self.assistant.board.push(self.future_moves.pop())
        self.current_suggestion = None
        self.last_move = self.assistant.board.peek() if self.assistant.board.move_stack else None
        self._refresh_board()

    def _set_board_size(self, value: object) -> None:
        """Board size is fixed. Kept as a no-op for backwards compatibility."""

        return

    def _sync_board_canvas(self, size: int) -> None:
        size = max(320, min(900, size))
        self.canvas.configure(width=size, height=size, scrollregion=(0, 0, size, size))
        self.canvas.grid_propagate(False)
        if hasattr(self, "board_wrap"):
            self.board_wrap.configure(width=size, height=size)
            self.board_wrap.grid_propagate(False)
            self.board_wrap.columnconfigure(0, weight=0, minsize=size)
            self.board_wrap.rowconfigure(0, weight=0, minsize=size)
        if hasattr(self, "center"):
            self.center.columnconfigure(0, weight=0, minsize=size)

    def _reload_piece_images(self) -> None:
        self.piece_images = self._load_piece_images()

    def _draw_board(self) -> None:
        self._draw_board_impl()
        return

    def _draw_board_impl(self) -> None:
        canvas = self.canvas
        canvas.delete("all")
        board = self.assistant.board
        square_size = self.square
        flipped = bool(self.board_flipped.get())
        move = self.current_suggestion.move if self.current_suggestion else None
        highlight = {move.from_square, move.to_square} if move else set()
        if self.last_move is not None:
            highlight.add(self.last_move.from_square)
            highlight.add(self.last_move.to_square)
        if self.drag is not None and "from_square" in self.drag:
            highlight.add(int(self.drag["from_square"]))  # type: ignore[arg-type]

        for visual_rank in range(8):
            for visual_file in range(8):
                if flipped:
                    actual_file = 7 - visual_file
                    actual_rank = visual_rank  # visual top = actual rank 1
                else:
                    actual_file = visual_file
                    actual_rank = 7 - visual_rank  # visual top = actual rank 8
                square = chess.square(actual_file, actual_rank)
                x0 = visual_file * square_size
                y0 = visual_rank * square_size
                x1 = x0 + square_size
                y1 = y0 + square_size
                color = self.board_light if (visual_file + visual_rank) % 2 == 0 else self.board_dark
                canvas.create_rectangle(x0, y0, x1, y1, fill=color, outline=color)

                if square in highlight:
                    canvas.create_rectangle(x0 + 3, y0 + 3, x1 - 3, y1 - 3, outline=MOVE_COLOR, width=4)
                if square in self.right_highlights:
                    canvas.create_rectangle(
                        x0 + 5,
                        y0 + 5,
                        x1 - 5,
                        y1 - 5,
                        fill="#ef4444",
                        outline="",
                        stipple="gray50",
                        tags="right-highlight",
                    )
                if board.is_check() and board.piece_at(square) and board.piece_at(square).piece_type == chess.KING and board.piece_at(square).color == board.turn:
                    canvas.create_rectangle(x0 + 3, y0 + 3, x1 - 3, y1 - 3, outline=CHECK_COLOR, width=4)

                piece = board.piece_at(square)
                if piece is not None:
                    cx = x0 + square_size / 2
                    cy = y0 + square_size / 2
                    self._draw_piece(canvas, piece, square, cx, cy)

                # Круг вокруг фигур, которые можно взять
                if square in self.hanging_pieces:
                    canvas.create_oval(
                        x0 + square_size * 0.18,
                        y0 + square_size * 0.18,
                        x1 - square_size * 0.18,
                        y1 - square_size * 0.18,
                        outline="#22c55e",
                        width=4,
                        tags="hanging-piece",
                    )

                canvas.create_text(x0 + 4, y0 + 4, text=chess.square_name(square), anchor="nw", fill="#666666", font=("Segoe UI", 8))

        # Chess.com-style round verdict mark above the piece, slightly to its right.
        if self.last_move is not None and self.last_move_verdict:
            last_square = self.last_move.to_square
            cx, cy = _square_center(last_square, square_size, flipped=flipped)
            mark = _move_mark(self.last_move_verdict)
            mark_color = _move_color(self.last_move_verdict)
            radius = max(12, min(20, square_size // 5))
            badge_x = cx + square_size * 0.35
            badge_y = cy - square_size * 0.35
            badge_x = max(radius + 2, min(square_size * 8 - radius - 2, badge_x))
            badge_y = max(radius + 2, min(square_size * 8 - radius - 2, badge_y))
            canvas.create_oval(
                badge_x - radius,
                badge_y - radius,
                badge_x + radius,
                badge_y + radius,
                fill=mark_color,
                outline="#ffffff",
                width=2,
                tags="move-verdict",
            )
            canvas.create_text(
                badge_x,
                badge_y - 1,
                text=mark,
                fill="#ffffff",
                font=("Segoe UI", max(9, int(radius * 0.75)), "bold"),
                tags="move-verdict",
            )

        # Right-button drawing, Chess.com style: orange arrows + half-red squares.
        arrows = list(self.right_arrows)
        if self.right_drag_from is not None and self.right_drag_to is not None and self.right_drag_from != self.right_drag_to:
            arrows.append((self.right_drag_from, self.right_drag_to))
        for source, target in arrows:
            start = _square_center(source, square_size, flipped=flipped)
            end = _square_center(target, square_size, flipped=flipped)
            canvas.create_line(
                start[0],
                start[1],
                end[0],
                end[1],
                arrow=tk.LAST,
                width=4,
                fill="#f97316",
                arrowshape=(14, 18, 6),
                tags="right-arrow",
            )

        if move is not None:
            start = _square_center(move.from_square, square_size, flipped=flipped)
            end = _square_center(move.to_square, square_size, flipped=flipped)
            canvas.create_line(start[0], start[1], end[0], end[1], arrow=tk.LAST, width=3, fill=MOVE_COLOR)
            self.best_move_text.set(f"Лучший ход: {self.current_suggestion.san} ({move.uci()})")
        else:
            self.best_move_text.set("Лучший ход: —")

        # Анимация взятия: вспышка и расширяющееся кольцо на клетке взятия
        if self.capture_effect_square is not None and self.capture_effect_start > 0:
            import time as _time
            elapsed = _time.time() - self.capture_effect_start
            if elapsed < self.capture_effect_duration:
                cx, cy = _square_center(self.capture_effect_square, square_size, flipped=flipped)
                progress = elapsed / self.capture_effect_duration
                radius = square_size * 0.5 * progress
                alpha = max(0, 1.0 - progress)
                color = f"#{int(255 * alpha):02x}{int(100 * alpha):02x}{int(50 * alpha):02x}"
                canvas.create_oval(
                    cx - radius,
                    cy - radius,
                    cx + radius,
                    cy + radius,
                    outline=color,
                    width=max(1, int(4 * alpha)),
                    tags="capture-effect",
                )
                inner = radius * 0.4
                canvas.create_oval(
                    cx - inner,
                    cy - inner,
                    cx + inner,
                    cy + inner,
                    outline="#ffffff",
                    width=max(1, int(2 * alpha)),
                    tags="capture-effect",
                )
                self.root.after(16, lambda: self._draw_board())
            else:
                self.capture_effect_square = None
                self.capture_effect_start = 0.0

    def _load_piece_images(self) -> dict[str, tk.PhotoImage]:
        """Render python-chess SVG pieces to Tk images with tksvg."""

        images: dict[str, tk.PhotoImage] = {}
        try:
            import tksvg
        except ImportError:
            return images

        try:
            tksvg.load(self.root)
        except Exception:
            return images

        piece_size = max(12, self.square - 8)
        for symbol in ("P", "N", "B", "R", "Q", "K", "p", "n", "b", "r", "q", "k"):
            piece = chess.Piece.from_symbol(symbol)
            svg = str(chess.svg.piece(piece, size=piece_size))
            try:
                images[symbol] = tk.PhotoImage(
                    master=self.root,
                    data=svg,
                    format="svg",
                    width=piece_size,
                    height=piece_size,
                )
            except tk.TclError:
                continue

        if self.piece_theme.get() in ("Минималистичные", "Простые", "Цветные"):
            return {}
        return images

    def _draw_piece(self, canvas: tk.Canvas, piece: chess.Piece, square: int, x: float, y: float) -> None:
        symbol = piece.symbol()
        tags = ("piece", f"piece-{square}", f"square-{square}", symbol)
        image = self.piece_images.get(symbol)
        theme = self.piece_theme.get()
        if image is not None and theme not in ("Минималистичные", "Простые", "Цветные"):
            canvas.create_image(x, y, image=image, tags=tags)
        else:
            # Text-based pieces
            if theme == "Простые":
                text = symbol.upper() if piece.color == chess.WHITE else symbol.lower()
            else:
                text = UNICODE_PIECES.get(symbol, symbol)
            if theme == "Цветные":
                fill = "#ffffff" if piece.color == chess.WHITE else "#111111"
            else:
                fill = "#111111"
            canvas.create_text(
                x,
                y,
                text=text,
                font=("DejaVu Sans", int(self.square * 0.62)),
                fill=fill,
                tags=tags,
            )

    def _clear_right_annotations(self) -> None:
        """Clear right-click highlights and arrows on left click."""
        if self.right_highlights or self.right_arrows or self.right_drag_from is not None:
            self.right_highlights = set()
            self.right_arrows = []
            self.right_drag_from = None
            self.right_drag_to = None
            self._draw_board()
            return True
        return False

    def _on_piece_press(self, event: tk.Event) -> None:
        if self.busy:
            return

        flipped = bool(self.board_flipped.get())
        square = _square_at(event.x, event.y, self.square, flipped=flipped)
        if square is None:
            return

        if self.placement_mode.get():
            self._handle_placement_click(square)
            return

        # Left click clears right-click annotations first.
        if self._clear_right_annotations():
            return

        board = self.assistant.board
        piece = board.piece_at(square)
        if piece is None or piece.color != board.turn:
            return
        if self.quick_bot.get() and piece.color != self.user_color:
            return

        items = self.canvas.find_withtag(f"piece-{square}")
        if not items:
            return

        item = items[0]
        self.drag = {
            "from_square": square,
            "symbol": piece.symbol(),
            "item": item,
            "origin": _square_center(square, self.square, flipped=flipped),
        }
        self.canvas.tag_raise(item)
        self._set_status(f"Перетаскивание {piece.symbol()} с {chess.square_name(square)}.")

    def _on_piece_motion(self, event: tk.Event) -> None:
        if not self.drag:
            return
        item = int(self.drag["item"])  # type: ignore[arg-type]
        self.canvas.coords(item, event.x, event.y)
        self.canvas.tag_raise(item)

    def _piece_value(self, piece: chess.Piece) -> int:
        return {
            chess.PAWN: 100,
            chess.KNIGHT: 320,
            chess.BISHOP: 330,
            chess.ROOK: 500,
            chess.QUEEN: 900,
            chess.KING: 20000,
        }.get(piece.piece_type, 0)

    def _is_piece_hanging(self, board: chess.Board, square: int) -> bool:
        """True if piece on square can be captured by opponent without fair recapture."""
        piece = board.piece_at(square)
        if piece is None:
            return False
        attackers = board.attackers(not piece.color, square)
        if not attackers:
            return False
        piece_val = self._piece_value(piece)
        for attacker_square in attackers:
            attacker = board.piece_at(attacker_square)
            if attacker is None:
                continue
            attacker_val = self._piece_value(attacker)
            defenders = board.attackers(piece.color, attacker_square)
            # Capture for free: attacker not defended at all
            if not defenders:
                return True
            # Bad trade: we lose more material than we gain
            if piece_val > attacker_val:
                return True
        return False

    def _has_hanging_piece(self, board: chess.Board, side: chess.Color) -> bool:
        """True if side has any piece that opponent can capture without fair recapture."""
        for square in board.pieces(chess.PAWN, side):
            if self._is_piece_hanging(board, square):
                return True
        for square in board.pieces(chess.KNIGHT, side):
            if self._is_piece_hanging(board, square):
                return True
        for square in board.pieces(chess.BISHOP, side):
            if self._is_piece_hanging(board, square):
                return True
        for square in board.pieces(chess.ROOK, side):
            if self._is_piece_hanging(board, square):
                return True
        for square in board.pieces(chess.QUEEN, side):
            if self._is_piece_hanging(board, square):
                return True
        for square in board.pieces(chess.KING, side):
            if self._is_piece_hanging(board, square):
                return True
        return False

    def _update_hanging_pieces(self) -> None:
        """Find all opponent pieces that can be captured by side to move."""
        self.hanging_pieces = set()
        if not self.highlight_hanging.get():
            return
        board = self.assistant.board
        attacker_color = board.turn
        target_color = not board.turn
        for square in board.pieces(chess.PAWN, target_color):
            if board.attackers(attacker_color, square):
                attackers = board.attackers(attacker_color, square)
                target = board.piece_at(square)
                if target is None:
                    continue
                target_val = self._piece_value(target)
                for attacker_square in attackers:
                    attacker = board.piece_at(attacker_square)
                    if attacker is None:
                        continue
                    attacker_val = self._piece_value(attacker)
                    defenders = board.attackers(target_color, attacker_square)
                    if not defenders or target_val > attacker_val:
                        self.hanging_pieces.add(square)
                        break
        for square in board.pieces(chess.KNIGHT, target_color):
            if board.attackers(attacker_color, square):
                attackers = board.attackers(attacker_color, square)
                target = board.piece_at(square)
                if target is None:
                    continue
                target_val = self._piece_value(target)
                for attacker_square in attackers:
                    attacker = board.piece_at(attacker_square)
                    if attacker is None:
                        continue
                    attacker_val = self._piece_value(attacker)
                    defenders = board.attackers(target_color, attacker_square)
                    if not defenders or target_val > attacker_val:
                        self.hanging_pieces.add(square)
                        break
        for square in board.pieces(chess.BISHOP, target_color):
            if board.attackers(attacker_color, square):
                attackers = board.attackers(attacker_color, square)
                target = board.piece_at(square)
                if target is None:
                    continue
                target_val = self._piece_value(target)
                for attacker_square in attackers:
                    attacker = board.piece_at(attacker_square)
                    if attacker is None:
                        continue
                    attacker_val = self._piece_value(attacker)
                    defenders = board.attackers(target_color, attacker_square)
                    if not defenders or target_val > attacker_val:
                        self.hanging_pieces.add(square)
                        break
        for square in board.pieces(chess.ROOK, target_color):
            if board.attackers(attacker_color, square):
                attackers = board.attackers(attacker_color, square)
                target = board.piece_at(square)
                if target is None:
                    continue
                target_val = self._piece_value(target)
                for attacker_square in attackers:
                    attacker = board.piece_at(attacker_square)
                    if attacker is None:
                        continue
                    attacker_val = self._piece_value(attacker)
                    defenders = board.attackers(target_color, attacker_square)
                    if not defenders or target_val > attacker_val:
                        self.hanging_pieces.add(square)
                        break
        for square in board.pieces(chess.QUEEN, target_color):
            if board.attackers(attacker_color, square):
                attackers = board.attackers(attacker_color, square)
                target = board.piece_at(square)
                if target is None:
                    continue
                target_val = self._piece_value(target)
                for attacker_square in attackers:
                    attacker = board.piece_at(attacker_square)
                    if attacker is None:
                        continue
                    attacker_val = self._piece_value(attacker)
                    defenders = board.attackers(target_color, attacker_square)
                    if not defenders or target_val > attacker_val:
                        self.hanging_pieces.add(square)
                        break
        for square in board.pieces(chess.KING, target_color):
            if board.attackers(attacker_color, square):
                attackers = board.attackers(attacker_color, square)
                target = board.piece_at(square)
                if target is None:
                    continue
                target_val = self._piece_value(target)
                for attacker_square in attackers:
                    attacker = board.piece_at(attacker_square)
                    if attacker is None:
                        continue
                    attacker_val = self._piece_value(attacker)
                    defenders = board.attackers(target_color, attacker_square)
                    if not defenders or target_val > attacker_val:
                        self.hanging_pieces.add(square)
                        break

    def _play_capture_effect(self, move: chess.Move) -> None:
        """Запуск анимации взятия: вспышка на клетке взятия."""
        self.capture_effect_square = move.to_square
        self.capture_effect_start = time.time()
        self._draw_board()

    def _on_piece_release(self, event: tk.Event) -> None:
        drag = self.drag
        self.drag = None
        if drag is None:
            return

        from_square = int(drag["from_square"])  # type: ignore[arg-type]
        flipped = bool(self.board_flipped.get())
        to_square = _square_at(event.x, event.y, self.square, flipped=flipped)

        if to_square is None or to_square == from_square:
            self._refresh_board()
            return

        move = self._move_from_drag(from_square, to_square)
        if move is None:
            self._refresh_board()
            return

        was_capture = self.assistant.board.is_capture(move)
        board_before = self.assistant.board.copy(stack=True)
        try:
            self.assistant.apply_move(move.uci())
        except ValueError:
            self._refresh_board()
            return

        self.current_suggestion = None
        self.future_moves.clear()
        self.last_move = move
        self._evaluate_last_move(move, board_before)
        self._refresh_board()
        if was_capture:
            self._play_capture_effect(move)
            self._play_sound("capture")
        else:
            self._play_sound("move")
        self._append_log(f"Перетащили фигуру: {move.uci()}.")
        if self.puzzle_solution is not None:
            self._check_puzzle_solution(move)
        # Всегда показываем подсказку после хода пользователя (почему зевок/неудачный ход)
        self.root.after(80, self.suggest_current)
        # Если игра с ботом и автоход включен — бот сходит после подсказки
        if self.quick_bot.get() and self.auto_bot_move.get():
            self.root.after(400, self._bot_move)
        if self.assistant.board.is_game_over(claim_draw=True) and not self.quick_bot.get():
            self._finish_game_if_over(record_match=True)
        elif self.assistant.board.is_game_over(claim_draw=True):
            self._review_game()

    def _on_right_press(self, event: tk.Event) -> None:
        flipped = bool(self.board_flipped.get())
        square = _square_at(event.x, event.y, self.square, flipped=flipped)
        if square is None:
            return
        self.right_drag_from = square
        self.right_drag_to = square
        self._draw_board()

    def _on_right_motion(self, event: tk.Event) -> None:
        if self.right_drag_from is None:
            return
        flipped = bool(self.board_flipped.get())
        square = _square_at(event.x, event.y, self.square, flipped=flipped)
        if square is None:
            return
        if square != self.right_drag_to:
            self.right_drag_to = square
            self._draw_board()

    def _on_right_release(self, event: tk.Event) -> None:
        if self.right_drag_from is None:
            return

        flipped = bool(self.board_flipped.get())
        source = self.right_drag_from
        target = _square_at(event.x, event.y, self.square, flipped=flipped)
        self.right_drag_from = None
        self.right_drag_to = None

        if target is None:
            self._draw_board()
            return

        if target == source:
            if source in self.right_highlights:
                self.right_highlights.remove(source)
            else:
                self.right_highlights.add(source)
        else:
            self.right_arrows.append((source, target))

        self._draw_board()

    def _move_from_drag(self, from_square: int, to_square: int) -> Optional[chess.Move]:
        board = self.assistant.board
        piece = board.piece_at(from_square)
        if piece is None:
            return None

        promotion = None
        if piece.piece_type == chess.PAWN and chess.square_rank(to_square) in (0, 7):
            promotion = self._ask_promotion()

        move = chess.Move(from_square, to_square, promotion=promotion)
        if move not in board.legal_moves:
            return None
        return move

    def _ask_promotion(self) -> int:
        answer = simpledialog.askstring(
            "Превращение пешки",
            "В какую фигуру превратить? q = ферзь, r = ладья, b = слон, n = конь",
            initialvalue="q",
            parent=self.root,
        )
        key = (answer or "q").strip().lower()
        return {
            "q": chess.QUEEN,
            "queen": chess.QUEEN,
            "ф": chess.QUEEN,
            "ферзь": chess.QUEEN,
            "r": chess.ROOK,
            "rook": chess.ROOK,
            "л": chess.ROOK,
            "ладья": chess.ROOK,
            "b": chess.BISHOP,
            "bishop": chess.BISHOP,
            "с": chess.BISHOP,
            "слон": chess.BISHOP,
            "n": chess.KNIGHT,
            "knight": chess.KNIGHT,
            "к": chess.KNIGHT,
            "конь": chess.KNIGHT,
        }.get(key, chess.QUEEN)

    def _region(self) -> Optional[tuple[int, int, int, int]]:
        values = [
            self.region_left.get().strip(),
            self.region_top.get().strip(),
            self.region_width.get().strip(),
            self.region_height.get().strip(),
        ]
        if not any(values):
            return None
        if not all(values):
            raise ValueError("Заполните все 4 поля области L T W H или оставьте все пустыми.")
        numbers = tuple(int(v) for v in values)
        if numbers[2] <= 0 or numbers[3] <= 0:
            raise ValueError("Ширина и высота области должны быть > 0.")
        return numbers

    def _set_status(self, text: str) -> None:
        self.status_text.set(text)

    def _append_log(self, text: str) -> None:
        self.log.configure(state=tk.NORMAL)
        self.log.insert(tk.END, text + "\n")
        self.log.see(tk.END)
        self.log.configure(state=tk.DISABLED)

    def _clear_log(self) -> None:
        self.log.configure(state=tk.NORMAL)
        self.log.delete("1.0", tk.END)
        self.log.configure(state=tk.DISABLED)

    def _choose_screenshot(self) -> None:
        path = filedialog.asksaveasfilename(defaultextension=".png", filetypes=[("PNG", "*.png"), ("Все файлы", "*.*")])
        if path:
            self.screenshot_path.set(path)

    def _choose_templates(self) -> None:
        path = filedialog.askdirectory()
        if path:
            self.templates_dir.set(path)

    def _choose_stockfish(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("Stockfish", "stockfish*.exe"), ("EXE", "*.exe"), ("Все файлы", "*.*")])
        if path:
            self.stockfish_path.set(path)

    def _on_close(self) -> None:
        for callback_id in (self.auto_after_id, self.poll_after_id):
            if callback_id is not None:
                try:
                    self.root.after_cancel(callback_id)
                except tk.TclError:
                    pass
        self.root.destroy()


def _square_at(x: float, y: float, square_size: int = SQUARE, flipped: bool = False) -> Optional[int]:
    file_index = int(x // square_size)
    rank_from_top = int(y // square_size)
    if not (0 <= file_index <= 7 and 0 <= rank_from_top <= 7):
        return None
    if x < 0 or y < 0:
        return None
    if flipped:
        # When flipped, visual left is actual h-file, visual top is actual rank 1
        actual_file = 7 - file_index
        actual_rank = rank_from_top  # visual top = actual rank 1 (rank index 0)
    else:
        actual_file = file_index
        actual_rank = 7 - rank_from_top  # visual top = actual rank 8 (rank index 7)
    return chess.square(actual_file, actual_rank)


def _square_center(square: int, square_size: int = SQUARE, flipped: bool = False) -> tuple[float, float]:
    file_index = chess.square_file(square)
    rank = chess.square_rank(square)
    if flipped:
        visual_file = 7 - file_index
        visual_rank_from_top = rank  # actual rank 0 is at visual top
    else:
        visual_file = file_index
        visual_rank_from_top = 7 - rank  # actual rank 7 is at visual top
    return (
        visual_file * square_size + square_size / 2,
        visual_rank_from_top * square_size + square_size / 2,
    )


def _board_from_fen(fen: str) -> chess.Board:
    board = chess.Board(fen.strip())
    if not board.is_valid():
        raise ValueError("Некорректный FEN.")
    return board


def main() -> int:
    root = tk.Tk()
    ChessAssistantApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
