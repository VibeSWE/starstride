//! ASCII-only UI text helpers.
//!
//! Bevy's built-in fallback font only covers printable ASCII, so any other
//! glyph (em dashes, bullets, check marks, degree signs, arrows ...) renders as
//! an empty "tofu" box. Every string that reaches a `Text` node, including
//! data-driven names and descriptions from `assets/data/*.json`, goes through
//! [`ascii_ui`] first. Pure and WASM-safe.

/// True when `s` only contains printable ASCII (plus `\n` line breaks).
pub fn is_printable_ascii(s: &str) -> bool {
    s.chars()
        .all(|c| c == '\n' || (c.is_ascii() && !c.is_ascii_control()))
}

/// ASCII stand-in for a common typographic character, or `None` to drop it.
fn ascii_replacement(c: char) -> Option<&'static str> {
    Some(match c {
        '\u{2014}' | '\u{2015}' => "-", // em dash / horizontal bar
        '\u{2010}'..='\u{2013}' | '\u{2212}' => "-", // hyphens, en dash, minus
        '\u{2022}' | '\u{00B7}' | '\u{2219}' | '\u{25CF}' => "|", // bullets
        '\u{2018}' | '\u{2019}' | '\u{201A}' | '\u{2032}' => "'",
        '\u{201C}' | '\u{201D}' | '\u{201E}' | '\u{2033}' => "\"",
        '\u{2026}' => "...",
        '\u{00B0}' => "deg",
        '\u{00D7}' | '\u{2715}' | '\u{2716}' => "x",
        '\u{2713}' | '\u{2714}' | '\u{2705}' => "[OK]",
        '\u{2190}' | '\u{25C0}' | '\u{25C2}' | '\u{2039}' | '\u{00AB}' => "<",
        '\u{2192}' | '\u{25B6}' | '\u{25B8}' | '\u{203A}' | '\u{00BB}' => ">",
        '\u{2191}' | '\u{25B2}' => "^",
        '\u{2193}' | '\u{25BC}' => "v",
        '\u{2605}' | '\u{2606}' | '\u{2726}' | '\u{2727}' => "*",
        '\u{00A0}' | '\u{2002}'..='\u{200A}' | '\u{202F}' => " ",
        '\u{00E9}' | '\u{00E8}' | '\u{00EA}' => "e",
        '\u{00E1}' | '\u{00E0}' | '\u{00E2}' | '\u{00E4}' => "a",
        '\u{00F3}' | '\u{00F6}' | '\u{00F4}' => "o",
        '\u{00FA}' | '\u{00FC}' => "u",
        '\u{00ED}' => "i",
        '\u{00F1}' => "n",
        '\u{00E7}' => "c",
        '\t' => " ",
        _ => return None,
    })
}

/// Converts any string into printable ASCII for Bevy's default font: common
/// punctuation is mapped (`—` -> `-`, `•` -> `|`, `°` -> `deg`, `✓` -> `[OK]`,
/// `×` -> `x`, arrows -> `<`/`>`), other non-ASCII glyphs and control
/// characters (except `\n`) are dropped. Already-clean input is returned as-is.
pub fn ascii_ui(s: &str) -> String {
    if is_printable_ascii(s) {
        return s.to_string();
    }
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        if c == '\n' || (c.is_ascii() && !c.is_ascii_control()) {
            out.push(c);
        } else if let Some(rep) = ascii_replacement(c) {
            out.push_str(rep);
        }
    }
    out
}

/// Shortens `s` to at most `max_chars` characters (including the trailing
/// `"..."`), cutting on a word boundary and trimming dangling punctuation.
/// Strings that already fit are returned unchanged.
pub fn truncate_description(s: &str, max_chars: usize) -> String {
    let trimmed = s.trim();
    if trimmed.chars().count() <= max_chars {
        return trimmed.to_string();
    }
    const ELLIPSIS: &str = "...";
    if max_chars <= ELLIPSIS.len() {
        return ELLIPSIS[..max_chars].to_string();
    }
    let budget = max_chars - ELLIPSIS.len();
    let head: String = trimmed.chars().take(budget).collect();
    // Prefer the last whitespace inside the budget so no word is cut in half.
    let cut = match head.rfind(char::is_whitespace) {
        Some(i) if i > budget / 2 => &head[..i],
        _ => head.as_str(),
    };
    let cut = cut.trim_end_matches(|c: char| c.is_whitespace() || ",;:-|(".contains(c));
    format!("{cut}{ELLIPSIS}")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ascii_ui_maps_typographic_glyphs() {
        assert_eq!(ascii_ui("A \u{2014} B"), "A - B");
        assert_eq!(ascii_ui("A \u{2022} B"), "A | B");
        assert_eq!(ascii_ui("90\u{00B0}"), "90deg");
        assert_eq!(ascii_ui("SLOPE \u{2713}"), "SLOPE [OK]");
        assert_eq!(ascii_ui("x2 \u{00D7}3"), "x2 x3");
        assert_eq!(ascii_ui("\u{2190} \u{2192} \u{25B8} \u{2605}"), "< > > *");
        assert_eq!(ascii_ui("caf\u{00E9}\u{2026}"), "cafe...");
        assert_eq!(ascii_ui("emoji \u{1F680}!"), "emoji !");
        assert_eq!(ascii_ui("line1\nline2\ttab"), "line1\nline2 tab");
        let all = "\u{2014}\u{2022}\u{00B0}\u{2713}\u{00D7}\u{25B8}\u{2605}\u{2190}\u{2192}";
        assert!(is_printable_ascii(&ascii_ui(all)));
    }

    #[test]
    fn truncate_description_respects_limit_and_word_boundaries() {
        let short = "Sunlit highland circuit.";
        assert_eq!(truncate_description(short, 175), short);
        let long = "word ".repeat(80);
        let t = truncate_description(&long, 40);
        assert!(t.chars().count() <= 40, "{t}");
        assert!(t.ends_with("...") && !t.contains("wor..."), "{t}");
        let t = truncate_description(&"x".repeat(300), 20);
        assert_eq!(t.chars().count(), 20);
        assert!(t.ends_with("..."));
        assert_eq!(truncate_description("abcdef", 2), "..");
        assert_eq!(
            truncate_description("Grand Harbor, Frostpeak Ski-Jump", 20),
            "Grand Harbor..."
        );
    }
}
