import unittest

from mc_tg_gradient import (
    NewlineSegment,
    PlainSegment,
    VisualSegment,
    parse_minimessage,
    plain_html_from_chars,
    plain_text_from_chars,
    segment_chars,
)


class MiniMessageTests(unittest.TestCase):
    def test_two_stop_gradient_endpoints(self) -> None:
        chars = parse_minimessage("<gradient:#FF00E0:#00E5FF>ABC</gradient>")
        self.assertEqual(plain_text_from_chars(chars), "ABC")
        self.assertEqual(chars[0].color, (255, 0, 224))
        self.assertEqual(chars[1].color, (128, 114, 240))
        self.assertEqual(chars[2].color, (0, 229, 255))

    def test_three_stop_gradient_and_phase(self) -> None:
        c0 = parse_minimessage("<gradient:red:yellow:blue>ABCD</gradient>")
        self.assertEqual(c0[0].color, (255, 85, 85))
        self.assertEqual(c0[-1].color, (85, 85, 255))

        c_phased = parse_minimessage("<gradient:red:yellow:blue:0.5>ABCD</gradient>")
        self.assertNotEqual([c.color for c in c0], [c.color for c in c_phased])

    def test_rainbow_and_reverse(self) -> None:
        fwd = parse_minimessage("<rainbow>ABCDEF</rainbow>")
        rev = parse_minimessage("<rainbow:!>ABCDEF</rainbow>")
        self.assertEqual(len(fwd), 6)
        self.assertTrue(all(c.color is not None for c in fwd))
        self.assertNotEqual([c.color for c in fwd], [c.color for c in rev])

    def test_transition_named_hex_and_nested_override(self) -> None:
        chars = parse_minimessage(
            "<gradient:#000000:#FFFFFF>A<#FF0000>B</#FF0000>C</gradient> <transition:red:blue:0.5>D</transition>"
        )
        self.assertEqual(plain_text_from_chars(chars), "ABC D")
        self.assertEqual(chars[0].color, (0, 0, 0))
        self.assertEqual(chars[1].color, (255, 0, 0))  # inner override
        self.assertEqual(chars[2].color, (255, 255, 255))  # outer gradient continued
        self.assertIsNone(chars[3].color)
        self.assertEqual(chars[4].color, (170, 85, 170))  # midpoint between red (255,85,85) and blue (85,85,255)

    def test_decorations_negations_reset_newline_and_shadow(self) -> None:
        chars = parse_minimessage(
            "<b>A<!b>B<bold:false>C<i:true>D<u>E<st>F<obf>G<shadow:#11223344>H<reset>I<newline>J<br>K"
        )
        text = plain_text_from_chars(chars)
        self.assertEqual(text, "ABCDEFGHI\nJ\nK")
        self.assertTrue(chars[0].bold)
        self.assertFalse(chars[1].bold)
        self.assertFalse(chars[2].bold)
        self.assertTrue(chars[3].italic)
        self.assertTrue(chars[4].underlined)
        self.assertTrue(chars[5].strikethrough)
        self.assertTrue(chars[6].obfuscated)
        self.assertEqual(chars[7].shadow_color, (0x11, 0x22, 0x33, 0x44))
        # Reset cleared everything on 'I'
        self.assertFalse(chars[8].bold)
        self.assertFalse(chars[8].italic)
        self.assertFalse(chars[8].underlined)
        self.assertFalse(chars[8].strikethrough)
        self.assertFalse(chars[8].obfuscated)
        self.assertIsNone(chars[8].shadow_color)

    def test_literals_escapes_and_non_visual_tags(self) -> None:
        raw = r"\<gradient:#FF0000:#00FF00> 2 < 3 <3 <hover:show_text:'<red>tip'><click:run_command:/say hi><font:default>Привет</font></click></hover>"
        chars = parse_minimessage(raw)
        self.assertEqual(plain_text_from_chars(chars), "<gradient:#FF0000:#00FF00> 2 < 3 <3 Привет")

        html_out = plain_html_from_chars(parse_minimessage("<b>2 < 3 & 5 > 4</b> <gradient:#FF0000:#00FF00><u>мир</u></gradient>"))
        self.assertEqual(html_out, "<b>2 &lt; 3 &amp; 5 &gt; 4</b> <u>мир</u>")

    def test_hybrid_full_and_plain_segmentation(self) -> None:
        chars = parse_minimessage("Привет <gradient:#FF00E0:#00E5FF>RGB мир</gradient>\nПока")

        hyb = segment_chars(chars, "hybrid")
        self.assertIsInstance(hyb[0], PlainSegment)
        self.assertIsInstance(hyb[1], VisualSegment)
        self.assertIsInstance(hyb[2], NewlineSegment)
        self.assertIsInstance(hyb[3], PlainSegment)
        self.assertEqual(plain_text_from_chars(hyb[1].chars), "RGB мир")

        full = segment_chars(chars, "full")
        self.assertIsInstance(full[0], VisualSegment)
        self.assertIsInstance(full[1], NewlineSegment)
        self.assertIsInstance(full[2], VisualSegment)

        pln = segment_chars(chars, "plain")
        self.assertIsInstance(pln[0], PlainSegment)
        self.assertIsInstance(pln[1], NewlineSegment)
        self.assertIsInstance(pln[2], PlainSegment)


if __name__ == "__main__":
    unittest.main()
