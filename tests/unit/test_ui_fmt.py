"""External text is escaped before Markdown rendering (no images, links text, HTML, LaTeX, directives)."""
from app.ui.fmt import plain


def test_plain_escapes_markdown_specials():
    import re
    out = plain("![x](http://evil/p.png) <img src=x> $x$ :red[a] *b* `c` #1")
    # every Markdown/HTML/LaTeX/directive character is backslash-escaped
    assert not re.search(r"(?<!\\)[!\[\]()<>$:*`#]", out)
    for raw in ("![", "](", "$x$", ":red[", "*b*", "`c`"):
        assert raw not in out
    assert plain(None) == "" and plain("Acme") == "Acme"


def test_plain_is_reversible_text():
    import re
    s = "BHP Group Ltd. (A&B) 3-for-1 split: 100% #1"
    assert re.sub(r"\\(.)", r"\1", plain(s)) == s
