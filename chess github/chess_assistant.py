#!/usr/bin/env python3
"""Small local chess assistant CLI.

The board, move legality, PGN and FEN handling are provided by python-chess.
The move suggestion is a small built-in heuristic search; it is not Stockfish
and does not claim to choose a perfect move.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Optional

try:
    import chess
    import chess.engine
    import chess.pgn
except ImportError as exc:  # pragma: no cover - exercised manually
    raise SystemExit(
        "Не найден пакет python-chess. Установите зависимости: "
        "python -m pip install -r requirements.txt"
    ) from exc


MATE_SCORE = 100_000
PIECE_VALUES = {
    chess.PAWN: 100,
    chess.KNIGHT: 320,
    chess.BISHOP: 330,
    chess.ROOK: 500,
    chess.QUEEN: 900,
    chess.KING: 20_000,
}


class IllegalMoveError(ValueError):
    """Raised when a user-supplied move is not legal in the current position."""


@dataclass(frozen=True)
class Suggestion:
    """A suggested legal move plus the engine's heuristic score."""

    move: chess.Move
    san: str
    uci: str
    score: int
    depth: int


@dataclass(frozen=True)
class CommandResult:
    message: str
    quit: bool = False
    show_board: bool = False


class ChessAssistant:
    """Maintain a chess position and expose simple assistant operations."""

    def __init__(self, board: Optional[chess.Board] = None) -> None:
        self.board = chess.Board() if board is None else board.copy(stack=True)

    def reset(self) -> None:
        self.board.reset()

    def set_fen(self, fen: str) -> None:
        try:
            self.board.set_fen(fen.strip())
        except ValueError as exc:
            raise IllegalMoveError(f"Некорректный FEN: {exc}") from exc

    def fen(self) -> str:
        return self.board.fen()

    def pgn(self) -> str:
        game = chess.pgn.Game.from_board(self.board)
        return str(game).strip()

    def format_board(self) -> str:
        return str(self.board)

    def turn_name(self) -> str:
        return "Белые" if self.board.turn == chess.WHITE else "Черные"

    def legal_moves_san(self) -> list[str]:
        return sorted(self.board.san(move) for move in self.board.legal_moves)

    def legal_moves_uci(self) -> list[str]:
        return sorted(move.uci() for move in self.board.legal_moves)

    def status(self) -> str:
        board = self.board
        lines: list[str] = []

        if board.is_checkmate():
            winner = "Черные" if board.turn == chess.WHITE else "Белые"
            lines.append(f"Мат. Победили {winner}.")
        elif board.is_stalemate():
            lines.append("Пат. Ничья.")
        elif board.is_insufficient_material():
            lines.append("Ничья: недостаточно материала для мата.")
        elif board.is_seventyfive_moves():
            lines.append("Ничья: правило 75 ходов.")
        elif board.is_fivefold_repetition():
            lines.append("Ничья: пятикратное повторение позиции.")
        elif board.can_claim_draw():
            lines.append("Позиция допускает запрос ничьей.")
        else:
            lines.append(f"Ходят {self.turn_name()}.")

        if not board.is_game_over() and board.is_check():
            lines.append("Шах.")

        lines.append(
            f"Номер хода: {board.fullmove_number}; "
            f"полуходов с последнего взятия/пешечного хода: {board.halfmove_clock}."
        )
        return "\n".join(lines)

    def apply_move(self, move_text: str) -> chess.Move:
        move = self._parse_move(move_text)
        self.board.push(move)
        return move

    def undo(self) -> chess.Move:
        if not self.board.move_stack:
            raise IllegalMoveError("Нечего отменять: история ходов пуста.")
        return self.board.pop()

    def suggest(self, depth: int = 2) -> Optional[Suggestion]:
        return suggest_move(self.board, depth=depth)

    def suggest_perfect(
        self,
        depth: int = 8,
        time_limit: float = 0.05,
        engine_path: Optional[str] = None,
    ) -> Optional[Suggestion]:
        """Return the strongest move available.

        Uses Stockfish if a binary is available, otherwise falls back to the
        built-in heuristic. No chess engine can honestly promise perfection in
        every position; this returns the best move the available engine finds.
        """

        return BestMoveEngine(
            engine_path=engine_path,
            depth=depth,
            time_limit=time_limit,
        ).choose(self.board)

    # Backwards-friendly alias for callers that prefer a neutral name.
    def best_move(
        self,
        depth: int = 8,
        time_limit: float = 0.05,
        engine_path: Optional[str] = None,
    ) -> Optional[Suggestion]:
        return self.suggest_perfect(depth=depth, time_limit=time_limit, engine_path=engine_path)

    def analyze(self, depth: int = 2) -> str:
        board = self.board
        legal_count = board.legal_moves.count()
        lines = [
            self.format_board(),
            "",
            self.status(),
            f"FEN: {self.fen()}",
            f"Легальных ходов: {legal_count}.",
            f"Материал (оценка белых, сантипешки): {_white_score(board)}.",
        ]
        suggestion = self.suggest(depth=depth)
        lines.append(format_suggestion(suggestion))
        return "\n".join(lines)

    def _parse_move(self, move_text: str) -> chess.Move:
        text = move_text.strip()
        if not text:
            raise IllegalMoveError("Пустой ход.")

        # Accept common castling notation with zeros as well as letter O.
        normalized = text.replace("0-0-0", "O-O-O").replace("0-0", "O-O")

        parsers = (self.board.parse_san, self.board.parse_uci)
        for parser in parsers:
            try:
                move = parser(normalized)
            except ValueError:
                continue
            if move in self.board.legal_moves:
                return move

        try:
            move = chess.Move.from_uci(normalized.lower())
        except ValueError:
            move = None
        if move is not None and move in self.board.legal_moves:
            return move

        legal_san = ", ".join(self.legal_moves_san()[:20])
        suffix = f" Примеры легальных ходов: {legal_san}." if legal_san else ""
        raise IllegalMoveError(f"Нелегальный ход в этой позиции: {move_text!r}.{suffix}")


def suggest_move(board: chess.Board, depth: int = 2) -> Optional[Suggestion]:
    """Return a legal move using a small alpha-beta material search.

    This is intentionally modest: it is a useful assistant, not a replacement
    for a strong chess engine. The input board is not modified.
    """

    if depth < 1:
        raise ValueError("Глубина должна быть >= 1.")
    if board.is_game_over(claim_draw=True):
        return None

    legal_moves = _ordered_moves(board)
    if not legal_moves:
        return None

    best_score = -math.inf
    best_move = legal_moves[0]

    work_board = board.copy(stack=False)
    for move in legal_moves:
        work_board.push(move)
        score = -_negamax(work_board, depth - 1, -math.inf, math.inf)
        work_board.pop()

        if score > best_score:
            best_score = score
            best_move = move

    san = board.san(best_move)
    return Suggestion(
        move=best_move,
        san=san,
        uci=best_move.uci(),
        score=int(round(best_score)) if math.isfinite(best_score) else 0,
        depth=depth,
    )


@dataclass(frozen=True)
class BestMoveEngine:
    """Choose a move with Stockfish if present, else use the local heuristic."""

    engine_path: Optional[str] = None
    depth: int = 8
    time_limit: float = 0.05

    def choose(self, board: chess.Board) -> Optional[Suggestion]:
        if board.is_game_over(claim_draw=True) or not board.legal_moves.count():
            return None

        stockfish_path = self._find_engine()
        if stockfish_path:
            suggestion = self._choose_with_stockfish(board, stockfish_path)
            if suggestion is not None:
                return suggestion

        # Conservative fallback. The built-in search is not a full chess engine.
        return suggest_move(board, depth=max(1, min(self.depth, 3)))

    def _find_engine(self) -> Optional[str]:
        candidates = [
            self.engine_path,
            os.environ.get("STOCKFISH_PATH"),
            os.environ.get("STOCKFISH_BIN"),
            shutil.which("stockfish"),
            shutil.which("stockfish.exe"),
            os.path.join(os.getcwd(), "stockfish.exe"),
            os.path.join(os.getcwd(), "stockfish"),
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "stockfish.exe"),
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "stockfish"),
        ]
        for candidate in candidates:
            if not candidate:
                continue
            path = shutil.which(str(candidate)) or str(candidate)
            if os.path.exists(path):
                return path
        return None

    def _choose_with_stockfish(self, board: chess.Board, stockfish_path: str) -> Optional[Suggestion]:
        engine = None
        try:
            # Hide Stockfish's own console window on Windows. The GUI itself
            # is a no-console app, and Stockfish communicates over stdin/stdout.
            creationflags = 0
            if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
                creationflags = subprocess.CREATE_NO_WINDOW
            engine = chess.engine.SimpleEngine.popen_uci(stockfish_path, creationflags=creationflags)
            limit = chess.engine.Limit(time=max(0.01, float(self.time_limit)), depth=max(1, int(self.depth)), nodes=100_000)
            result = engine.play(board, limit, info=chess.engine.INFO_SCORE)
            move = result.move
            if move is None or move not in board.legal_moves:
                return None

            info = result.info or {}
            score_obj = info.get("score")
            score_value = _score_to_int(score_obj)
            depth_value = int(info.get("depth", self.depth) or self.depth)
            san = board.san(move)
            return Suggestion(
                move=move,
                san=san,
                uci=move.uci(),
                score=score_value,
                depth=depth_value,
            )
        except (OSError, ValueError, chess.engine.EngineError):
            return None
        finally:
            if engine is not None:
                try:
                    engine.quit()
                except chess.engine.EngineError:
                    pass


def _score_to_int(score_obj: object, default: int = 0) -> int:
    if score_obj is None:
        return default
    try:
        # python-chess PovScore: score relative to the side to move.
        value = score_obj.relative.score(mate_score=MATE_SCORE)  # type: ignore[attr-defined]
    except (AttributeError, TypeError, ValueError):
        return default
    if value is None:
        return default
    return int(value)


def format_suggestion(suggestion: Optional[Suggestion]) -> str:
    if suggestion is None:
        return "Подсказка: нет доступных легальных ходов."

    score = suggestion.score
    if abs(score) >= MATE_SCORE - 1_000:
        score_text = "мат" if score > 0 else "мат против ходящей стороны"
    else:
        score_text = f"{score / 100:+.2f} пешки"

    return (
        f"Подсказка: {suggestion.san} ({suggestion.uci}). "
        f"Эвристическая оценка для ходящей стороны: {score_text}; "
        f"глубина поиска: {suggestion.depth}. Это не гарантия лучшего хода."
    )


def _negamax(board: chess.Board, depth: int, alpha: float, beta: float) -> float:
    if depth <= 0 or board.is_game_over(claim_draw=True):
        return _evaluate_relative(board)

    best = -math.inf
    for move in _ordered_moves(board):
        board.push(move)
        score = -_negamax(board, depth - 1, -beta, -alpha)
        board.pop()

        if score > best:
            best = score
        if score > alpha:
            alpha = score
        if alpha >= beta:
            break

    return best


def _evaluate_relative(board: chess.Board) -> int:
    if board.is_checkmate():
        return -MATE_SCORE + board.ply()
    if board.is_game_over(claim_draw=True):
        return 0
    score = _white_score(board)
    return score if board.turn == chess.WHITE else -score


def _white_score(board: chess.Board) -> int:
    score = 0
    for square, piece in board.piece_map().items():
        value = PIECE_VALUES[piece.piece_type]
        sign = 1 if piece.color == chess.WHITE else -1
        score += sign * value

        file_index = chess.square_file(square)
        rank_index = chess.square_rank(square)
        oriented_rank = rank_index if piece.color == chess.WHITE else 7 - rank_index

        # Tiny positional nudges. Keep it simple and predictable.
        central_file = file_index in (2, 3, 4, 5)
        central_rank = oriented_rank in (2, 3, 4, 5)
        if piece.piece_type in (chess.KNIGHT, chess.BISHOP):
            if central_file:
                score += sign * 4
            if central_rank:
                score += sign * 4
        elif piece.piece_type == chess.PAWN:
            score += sign * oriented_rank * 3

    return score


def _ordered_moves(board: chess.Board) -> list[chess.Move]:
    def move_key(move: chess.Move) -> tuple[int, int, int]:
        capture = 1 if board.is_capture(move) else 0
        promotion = 1 if move.promotion else 0
        check = 1 if board.gives_check(move) else 0
        return (capture, promotion, check)

    return sorted(board.legal_moves, key=move_key, reverse=True)


def execute_command(assistant: ChessAssistant, line: str) -> CommandResult:
    """Execute one CLI command. Used by main(); easy to test."""

    stripped = line.strip()
    if not stripped:
        return CommandResult("")

    parts = stripped.split(maxsplit=1)
    command = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if command in {"quit", "exit", "q", "выход"}:
        return CommandResult("До свидания.", quit=True)

    if command in {"help", "h", "?", "помощь", "команды"}:
        return CommandResult(HELP_TEXT)

    if command in {"new", "reset", "новая", "новая_партия", "сброс"}:
        assistant.reset()
        return CommandResult("Новая партия.", show_board=True)

    if command in {"show", "board", "доска", "показать"}:
        return CommandResult("", show_board=True)

    if command in {"moves", "legal", "ходы", "легальные"}:
        moves = assistant.legal_moves_san()
        if not moves:
            return CommandResult("Нет легальных ходов.")
        return CommandResult("Легальные ходы (SAN): " + ", ".join(moves))

    if command in {"move", "m", "ход", "сделать"}:
        if not arg:
            return CommandResult("Укажите ход: move e4, ход Nf3 или ход e2e4.")
        return _apply_move_command(assistant, arg)

    if command in {"undo", "back", "отменить", "назад"}:
        try:
            undone = assistant.undo()
        except IllegalMoveError as exc:
            return CommandResult(str(exc))
        return CommandResult(f"Отменен ход {undone.uci()}.", show_board=True)

    if command in {"suggest", "best", "advice", "подсказка", "совет", "лучший"}:
        depth = _parse_depth(arg, default=2)
        suggestion = assistant.suggest(depth=depth)
        return CommandResult(format_suggestion(suggestion))

    if command in {"perfect", "best-engine", "идеальный", "лучший-движок"}:
        depth = _parse_perfect_depth(arg, default=8)
        suggestion = assistant.suggest_perfect(depth=depth, time_limit=0.05)
        return CommandResult(format_suggestion(suggestion))

    if command in {"screen", "экран"}:
        try:
            from screen_assistant import analyze_screen
        except ImportError as exc:
            return CommandResult(f"Не удалось загрузить модуль экрана: {exc}")
        return CommandResult(analyze_screen(assistant, arg))

    if command in {"analyze", "analysis", "анализ", "разбор"}:
        depth = _parse_depth(arg, default=2)
        return CommandResult(assistant.analyze(depth=depth))

    if command in {"status", "статус"}:
        return CommandResult(assistant.status())

    if command in {"fen", "showfen"}:
        return CommandResult(assistant.fen())

    if command in {"setfen", "fenset", "задатьfen"}:
        if not arg:
            return CommandResult("Укажите FEN: setfen <FEN>.")
        try:
            assistant.set_fen(arg)
        except IllegalMoveError as exc:
            return CommandResult(str(exc))
        return CommandResult("Позиция задана по FEN.", show_board=True)

    if command in {"pgn", "показатьpgn"}:
        return CommandResult(assistant.pgn())

    # No command recognized: treat the whole line as a move, e.g. "e4" or "Nf3".
    return _apply_move_command(assistant, stripped)


def _apply_move_command(assistant: ChessAssistant, move_text: str) -> CommandResult:
    board_before = assistant.board.copy(stack=True)
    try:
        move = assistant.apply_move(move_text)
    except IllegalMoveError as exc:
        return CommandResult(str(exc))
    san = board_before.san(move)
    return CommandResult(f"Ход: {san} ({move.uci()}).", show_board=True)


def _parse_depth(arg: str, default: int) -> int:
    if not arg:
        return default
    try:
        value = int(arg)
    except ValueError:
        return default
    return max(1, min(value, 5))


def _parse_perfect_depth(arg: str, default: int) -> int:
    if not arg:
        return default
    try:
        value = int(arg)
    except ValueError:
        return default
    return max(1, min(value, 20))


HELP_TEXT = """Помощник для шахмат. Команды:
  new / новая                 — новая партия
  show / доска                — показать доску
  moves / ходы                — список легальных ходов
  move e4 / ход e4            — сделать ход SAN или UCI (e4, Nf3, e2e4, O-O, e7e8q)
  e4                          — то же самое без команды
  undo / отменить             — отменить последний ход
  suggest [1-5] / подсказка   — эвристическая подсказка легального хода
  perfect [1-20] / идеальный  — лучший ход через Stockfish, если он установлен
  screen [--region L T W H]   — снимок экрана + распознавание FEN + лучший ход
  analyze [1-5] / анализ      — статус, FEN, материал и подсказка
  status / статус             — состояние позиции
  fen                         — показать FEN
  setfen <FEN>                — задать позицию по FEN
  pgn                         — показать PGN
  help / помощь               — эта справка
  quit / выход                — выйти

Подсказки используют встроенную простую оценку, а не Stockfish. Легальность ходов проверяется python-chess."""


def main(argv: Optional[list[str]] = None) -> int:
    _ = argv  # CLI currently reads stdin; keep argv for future options.
    _configure_utf8()

    assistant = ChessAssistant()
    print("Помощник для шахмат. help / помощь — справка, quit / выход — выйти.")
    print(assistant.format_board())
    print(assistant.status())

    while True:
        try:
            line = input("\nchess> ")
        except (EOFError, KeyboardInterrupt):
            print("\nДо свидания.")
            return 0

        try:
            result = execute_command(assistant, line)
        except ValueError as exc:
            result = CommandResult(f"Ошибка: {exc}")

        if result.message:
            print(result.message)
        if result.show_board:
            print(assistant.format_board())
            print(assistant.status())
        if result.quit:
            return 0


def _configure_utf8() -> None:
    """Best-effort UTF-8 for Windows consoles and redirected streams."""

    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
