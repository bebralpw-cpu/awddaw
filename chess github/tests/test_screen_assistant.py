import unittest

import chess

from chess_assistant import ChessAssistant
from screen_assistant import _parse_screen_args, extract_fen_from_text


class ScreenAssistantTests(unittest.TestCase):
    def test_extract_valid_fen_from_text(self) -> None:
        fen = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
        text = f"Some OCR text\n{fen}\nmore text"
        self.assertEqual(extract_fen_from_text(text), fen)

    def test_extract_ignores_invalid_fen(self) -> None:
        self.assertIsNone(extract_fen_from_text("not a fen"))
        self.assertIsNone(extract_fen_from_text("8/8/8/8/8/8/8/8 w - - 0 1"))

    def test_suggest_perfect_returns_legal_move_without_stockfish(self) -> None:
        assistant = ChessAssistant()
        before = assistant.fen()
        suggestion = assistant.suggest_perfect(depth=2, time_limit=0.01, engine_path="definitely-not-stockfish")
        self.assertIsNotNone(suggestion)
        assert suggestion is not None
        self.assertIn(suggestion.move, assistant.board.legal_moves)
        self.assertEqual(assistant.fen(), before)

    def test_parse_screen_args(self) -> None:
        opts = _parse_screen_args("--region 10 20 800 800 --templates templates --depth 14 --time 0.3 --no-ocr")
        self.assertEqual(opts.region, (10, 20, 800, 800))
        self.assertEqual(opts.templates_dir, "templates")
        self.assertEqual(opts.depth, 14)
        self.assertEqual(opts.time_limit, 0.3)
        self.assertFalse(opts.use_ocr)


if __name__ == "__main__":
    unittest.main()
