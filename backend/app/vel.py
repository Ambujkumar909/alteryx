"""Velocity Expression Language -> DuckDB SQL translator.

Ports the frontend VEL grammar: [Column] refs, arithmetic, comparison, boolean,
IF/THEN/ELSEIF/ELSE/ENDIF, IIF, and a function library. Emits a SQL fragment.
"""
from __future__ import annotations

KEYWORDS = {"IF", "THEN", "ELSEIF", "ELSE", "ENDIF", "AND", "OR", "NOT", "IN", "NULL", "TRUE", "FALSE"}

# VEL function name -> SQL function name (DuckDB). Names not listed pass through lowercased.
FN = {
    "UPPERCASE": "upper", "LOWERCASE": "lower", "TITLECASE": "title_case",
    "TRIM": "trim", "TRIMLEFT": "ltrim", "TRIMRIGHT": "rtrim", "LENGTH": "length",
    "LEFT": "left", "RIGHT": "right", "REVERSESTRING": "reverse", "REVERSE": "reverse",
    "INT": "trunc",
    "ABS": "abs", "ROUND": "round", "FLOOR": "floor", "CEIL": "ceil", "CEILING": "ceil",
    "SQRT": "sqrt", "POW": "pow", "EXP": "exp", "LOG": "ln", "LOG10": "log10",
    "MOD": "mod", "MIN": "least", "MAX": "greatest", "SIGN": "sign", "RAND": "random",
    "COALESCE": "coalesce", "CONCAT": "concat", "REPLACE": "replace", "REPLACECHAR": "replace",
    "CONTAINS": "contains", "STARTSWITH": "starts_with", "ENDSWITH": "ends_with",
    "YEAR": "year", "MONTH": "month", "DAY": "day",
    # math / trig (DuckDB native)
    "SIN": "sin", "COS": "cos", "TAN": "tan", "ASIN": "asin", "ACOS": "acos",
    "ATAN": "atan", "ATAN2": "atan2", "SINH": "sinh", "COSH": "cosh", "TANH": "tanh",
    "FACTORIAL": "factorial", "TODEGREES": "degrees", "TORADIANS": "radians", "PI": "pi",
    # string / hash
    "MD5_ASCII": "md5", "MD5_UNICODE": "md5", "MD5_UTF8": "md5", "MD5": "md5",
    "REGEX_MATCH": "regexp_matches", "UUIDCREATE": "uuid",
    "CHARFROMINT": "chr", "CHARTOINT": "ord",
    # datetime extract
    "DATETIMEYEAR": "year", "DATETIMEMONTH": "month", "DATETIMEDAY": "day",
    "DATETIMEHOUR": "hour", "DATETIMEMINUTES": "minute", "DATETIMESECONDS": "second",
    "DATETIMEWEEKNUM": "week", "DATETIMEQUARTER": "quarter",
}

# VEL date-part extractors — their argument gets a null-safe TRY_CAST wrap.
DATE_EXTRACT = {
    "DATETIMEYEAR", "DATETIMEMONTH", "DATETIMEDAY", "DATETIMEHOUR",
    "DATETIMEMINUTES", "DATETIMESECONDS", "DATETIMEWEEKNUM", "DATETIMEQUARTER",
}


class VelError(Exception):
    pass


import re as _re
_NUM_LIT = _re.compile(r"^\(*[-+]?\d+(\.\d+)?([eE][-+]?\d+)?\)*$")


def _is_num_lit(s: str) -> bool:
    """True if an emitted SQL fragment is a bare numeric literal (possibly wrapped
    in parens / unary sign from the parser, e.g. '(-5)')."""
    return bool(_NUM_LIT.match(s.strip()))


# VEL functions whose result is textual. Used to decide whether '+' means
# arithmetic or Alteryx string concatenation.
STR_FNS = {
    "UPPERCASE", "LOWERCASE", "TITLECASE", "TRIM", "TRIMLEFT", "TRIMRIGHT",
    "LEFT", "RIGHT", "SUBSTRING", "REVERSESTRING", "REVERSE", "CONCAT",
    "REPLACE", "REPLACECHAR", "REGEX_REPLACE", "REPLACEFIRST", "PADLEFT",
    "PADRIGHT", "TOSTRING", "DATETIMEFORMAT", "GETLEFT", "GETRIGHT", "GETWORD",
    "GETPART", "STRIPQUOTES", "MD5", "MD5_ASCII", "MD5_UNICODE", "MD5_UTF8",
    "UUIDCREATE", "CHARFROMINT", "REGEX_REPLACECHAR",
}


def _unwrap(t: str) -> str:
    """Strip fully-balanced outer parentheses: '((a))' -> 'a', but '(a)+(b)' is left alone."""
    t = t.strip()
    while len(t) > 1 and t[0] == "(" and t[-1] == ")":
        depth = 0
        for i, ch in enumerate(t):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and i != len(t) - 1:
                    return t          # the opening paren closes early -> not a wrapper
        t = t[1:-1].strip()
    return t


def _lex(src: str):
    toks = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c in " \t\n\r":
            i += 1
            continue
        # comments
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            while i < n and src[i] != "\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            i += 2
            while i + 1 < n and not (src[i] == "*" and src[i + 1] == "/"):
                i += 1
            i += 2
            continue
        start = i
        if c == "[":
            i += 1
            name = ""
            while i < n and src[i] != "]":
                name += src[i]
                i += 1
            if i >= n:
                raise VelError("Unclosed [column]")
            i += 1
            toks.append(("col", name))
            continue
        if c in "\"'":
            q = c
            i += 1
            s = ""
            # Alteryx string literals are RAW: backslash is an ordinary character
            # (every Windows path in the D'Decor workflows is written unescaped, and
            # "...\Output\" must terminate at the quote). A quote of the other type
            # simply sits inside; there is no escape sequence.
            while i < n and src[i] != q:
                s += src[i]
                i += 1
            i += 1
            toks.append(("str", s))
            continue
        if c.isdigit() or (c == "." and i + 1 < n and src[i + 1].isdigit()):
            num = ""
            while i < n and (src[i].isdigit() or src[i] in "._"):
                num += src[i]
                i += 1
            toks.append(("num", num.replace("_", "")))
            continue
        if c.isalpha() or c == "_":
            ident = ""
            while i < n and (src[i].isalnum() or src[i] == "_"):
                ident += src[i]
                i += 1
            up = ident.upper()
            toks.append(("kw", up) if up in KEYWORDS else ("ident", ident))
            continue
        two = src[i:i + 2]
        if two in ("==", "!=", "<>", "<=", ">=", "&&", "||"):
            toks.append(("op", two))
            i += 2
            continue
        if c in "+-*/%<>=!":
            toks.append(("op", c))
            i += 1
            continue
        if c in "(),":
            toks.append(({"(": "lp", ")": "rp", ",": "comma"}[c], c))
            i += 1
            continue
        raise VelError(f"Unexpected char {c!r}")
        _ = start
    toks.append(("eof", ""))
    return toks


BIND = {
    "OR": (1, 2), "||": (1, 2), "AND": (3, 4), "&&": (3, 4),
    "==": (5, 6), "=": (5, 6), "!=": (5, 6), "<>": (5, 6), "<": (5, 6), "<=": (5, 6), ">": (5, 6), ">=": (5, 6),
    "+": (7, 8), "-": (7, 8), "*": (9, 10), "/": (9, 10), "%": (9, 10),
}
# Alteryx uses "=" for equality in formulas; accept both "=" and "==".
OPMAP = {"==": "=", "=": "=", "!=": "<>", "&&": "AND", "||": "OR", "%": "%"}


class _Parser:
    def __init__(self, toks):
        self.toks = toks
        self.p = 0
        self._str: set[str] = set()   # emitted fragments known to be textual

    def _ci(self, sql: str) -> str:
        """Fold a fragment for Alteryx's case-insensitive text comparison."""
        return f"lower(CAST({sql} AS VARCHAR))"

    def _in_sql(self, left: str, items: list, neg: bool) -> str:
        """IN / NOT IN over text ignores case, like every other Alteryx comparison."""
        op = "NOT IN" if neg else "IN"
        if items and any(self._is_str(i) for i in items):
            return f"({self._ci(left)} {op} ({', '.join(self._ci(i) for i in items)}))"
        return f"({left} {op} ({', '.join(items)}))"

    def _is_str(self, sql: str) -> bool:
        """Does this emitted fragment produce text? String literals and the
        string-returning function library are known statically; a bare column
        reference is unknown and treated as numeric (Alteryx does the same when
        neither operand is textual)."""
        return sql in self._str or _unwrap(sql).startswith("'")

    def peek(self):
        return self.toks[self.p]

    def nxt(self):
        t = self.toks[self.p]
        self.p += 1
        return t

    def expect(self, typ, val=None):
        t = self.nxt()
        if t[0] != typ or (val is not None and t[1] != val):
            raise VelError(f"Expected {val or typ}, got {t[1] or t[0]}")
        return t

    def parse(self):
        e = self.expr(0)
        if self.peek()[0] != "eof":
            raise VelError(f"Unexpected {self.peek()[1]}")
        return e

    def _inlist(self):
        self.expect("lp")
        items = []
        if self.peek()[0] != "rp":
            items.append(self.expr(0))
            while self.peek()[0] == "comma":
                self.nxt()
                items.append(self.expr(0))
        self.expect("rp")
        return items

    def expr(self, minbp):
        left = self.unary()
        while True:
            t = self.peek()
            if t[0] == "kw" and t[1] == "IN" and minbp <= 5:
                self.nxt()
                left = self._in_sql(left, self._inlist(), False)
                continue
            if (t[0] == "kw" and t[1] == "NOT" and minbp <= 5
                    and self.toks[self.p + 1][0] == "kw" and self.toks[self.p + 1][1] == "IN"):
                self.nxt()
                self.nxt()
                left = self._in_sql(left, self._inlist(), True)
                continue
            op = t[1] if t[0] == "op" else (t[1] if t[0] == "kw" and t[1] in ("AND", "OR") else None)
            if op is None or op not in BIND or BIND[op][0] < minbp:
                break
            self.nxt()
            right = self.expr(BIND[op][1])
            sqlop = OPMAP.get(op, op)
            # Alteryx overloads '+' as string concatenation. DuckDB's '+' is
            # arithmetic only and binder-errors on VARCHAR, so when either side is
            # known-textual emit '||' instead (NULL-propagating, same as Alteryx).
            if op == "+" and (self._is_str(left) or self._is_str(right)):
                left = f"(CAST({left} AS VARCHAR) || CAST({right} AS VARCHAR))"
                self._str.add(left)
                continue
            # Smart numeric comparison: when one side is a numeric literal, coerce
            # the other side with TRY_CAST(.. AS DOUBLE) so comparing a text column
            # against a number never binder-errors — junk text becomes NULL, which
            # fails the predicate (routes to false/reject) instead of crashing.
            if sqlop in ("<", "<=", ">", ">=", "=", "<>"):
                ln, rn = _is_num_lit(left), _is_num_lit(right)
                if not getattr(self, "portable", False) and ln and not rn:
                    right = f"TRY_CAST({right} AS DOUBLE)"
                elif not getattr(self, "portable", False) and rn and not ln:
                    left = f"TRY_CAST({left} AS DOUBLE)"
                elif self._is_str(left) or self._is_str(right):
                    # Alteryx compares TEXT without regard to case: a workflow that
                    # tests [Normalized Shipper] != "others" against the "Others" it
                    # set two tools earlier relies on it, and comparing case-
                    # sensitively sent every record down the wrong branch.
                    left, right = self._ci(left), self._ci(right)
            left = f"({left} {sqlop} {right})"
        return left

    def unary(self):
        t = self.peek()
        if t[0] == "op" and t[1] in ("-", "+", "!"):
            self.nxt()
            e = self.unary()
            return f"(NOT {e})" if t[1] == "!" else f"({t[1]}{e})"
        if t[0] == "kw" and t[1] == "NOT":
            self.nxt()
            return f"(NOT {self.unary()})"
        return self.primary()

    def primary(self):
        t = self.nxt()
        if t[0] == "num":
            return t[1]
        if t[0] == "str":
            esc = t[1].replace("'", "''")
            return f"'{esc}'"
        if t[0] == "col":
            qc = getattr(self, "ident_quote", '"')
            if qc == "`":  # MySQL
                return "`" + t[1].replace("`", "``") + "`"
            return '"' + t[1].replace('"', '""') + '"'
        if t[0] == "lp":
            e = self.expr(0)
            self.expect("rp")
            return f"({e})"
        if t[0] == "kw":
            if t[1] == "TRUE":
                return "TRUE"
            if t[1] == "FALSE":
                return "FALSE"
            if t[1] == "NULL":
                if self.peek()[0] == "lp":          # Alteryx spells it Null() too
                    self.nxt()
                    self.expect("rp")
                return "NULL"
            if t[1] == "IF":
                return self.parse_if()
            raise VelError(f"Unexpected keyword {t[1]}")
        if t[0] == "ident":
            if self.peek()[0] == "lp":
                self.nxt()
                args = []
                if self.peek()[0] != "rp":
                    args.append(self.expr(0))
                    while self.peek()[0] == "comma":
                        self.nxt()
                        args.append(self.expr(0))
                self.expect("rp")
                return self.call(t[1].upper(), args)
            return '"' + t[1].replace('"', '""') + '"'
        raise VelError(f"Unexpected {t[1] or t[0]}")

    def call(self, name, args):
        sql = self._call(name, args)
        if name in STR_FNS:
            self._str.add(sql)
        return sql

    def _call(self, name, args):
        if name == "ROUND" and len(args) == 2:
            # Alteryx Round(x, mult) rounds to the nearest MULTIPLE of mult —
            # Round(x, 1) is nearest integer, Round(x, 0.01) is two decimals.
            # SQL round(x, n) counts decimal DIGITS instead, so mapping directly
            # turned every Round(x, 1) in the D'Decor workbooks into one decimal
            # place. The reference PDF's '1,561,635' comes from multiple-semantics.
            # the outer round() strips binary-float artifacts (23 * 0.1 =
            # 2.3000000000000003) without touching real precision
            return (f"round((round(TRY_CAST({args[0]} AS DOUBLE) / ({args[1]})) "
                    f"* ({args[1]})), 10)")
        if name == "TOSTRING" and len(args) >= 2:
            # Alteryx: ToString(number, numDecimalPlaces, addThousandsSeparator).
            # Both extra arguments are authored as literals in practice, which is
            # what a format string needs; anything else falls back to a plain cast.
            dec = _unwrap(args[1])
            sep = _unwrap(args[2]) if len(args) > 2 else "0"
            if dec.isdigit():
                if sep not in ("0", "FALSE", "false"):
                    return f"format('{{:,.{int(dec)}f}}', TRY_CAST({args[0]} AS DOUBLE))"
                return f"printf('%.{int(dec)}f', TRY_CAST({args[0]} AS DOUBLE))"
            return f"CAST({args[0]} AS VARCHAR)"
        if name == "IIF":
            a = args + ["NULL"] * (3 - len(args))
            return f"(CASE WHEN {a[0]} THEN {a[1]} ELSE {a[2]} END)"
        if name == "SWITCH":
            # Switch(value, default, c1, r1, c2, r2, ...)
            val, default, rest = args[0], (args[1] if len(args) > 1 else "NULL"), args[2:]
            whens = " ".join(f"WHEN {rest[i]} THEN {rest[i + 1]}" for i in range(0, len(rest) - 1, 2))
            return f"(CASE {val} {whens} ELSE {default} END)"
        if name == "GETLEFT":
            return f"split_part({args[0]}, {args[1]}, 1)"
        if name == "GETRIGHT":
            return f"substr({args[0]}, position({args[1]} IN {args[0]}) + length({args[1]}))"
        if name == "GETWORD":
            return f"split_part({args[0]}, ' ', ({args[1]}) + 1)"
        if name == "GETPART":
            return f"split_part({args[0]}, {args[1]}, ({args[2]}) + 1)"
        if name == "COUNTWORDS":
            return f"length(regexp_split_to_array(trim({args[0]}), '\\s+'))"
        if name in ("REGEX_REPLACE",):
            return f"regexp_replace({args[0]}, {args[1]}, {args[2]}, 'g')"
        if name == "REPLACEFIRST":
            return f"regexp_replace({args[0]}, {args[1]}, {args[2]})"
        if name == "REGEX_COUNTMATCHES":
            return f"length(regexp_extract_all({args[0]}, {args[1]}))"
        if name == "STRIPQUOTES":
            return f"trim({args[0]}, '\"''')"
        if name == "FINDSTRING":
            return f"(position({args[1]} IN {args[0]}) - 1)"
        if name in ("NOW", "DATETIMENOW"):
            return "now()"
        if name in ("TODAY", "DATETIMETODAY"):
            return "current_date"
        # Every date operation is null-safe: blank / malformed / null inputs become
        # NULL (via TRY_CAST / try_strptime) rather than crashing the query, and a
        # NULL date never satisfies a comparison — it is simply not entertained.
        if name == "DATETIMEPARSE":
            return f"try_strptime({args[0]}, {args[1]})"
        if name == "DATETIMEFORMAT":
            return f"strftime(TRY_CAST({args[0]} AS TIMESTAMP), {args[1]})"
        if name == "TODATE":
            return f"TRY_CAST({args[0]} AS DATE)"
        if name == "TODATETIME":
            return f"TRY_CAST({args[0]} AS TIMESTAMP)"
        if name in ("DATEADD", "DATETIMEADD"):
            return f"(TRY_CAST({args[0]} AS TIMESTAMP) + ({args[1]} || ' ' || {args[2]})::INTERVAL)"
        if name in ("DATEDIFF", "DATETIMEDIFF"):
            return f"date_diff({args[2]}, TRY_CAST({args[1]} AS TIMESTAMP), TRY_CAST({args[0]} AS TIMESTAMP))"
        if name in DATE_EXTRACT:
            # year/month/day/… on a string column: null-safe cast first
            return f"{FN[name]}(TRY_CAST({args[0]} AS TIMESTAMP))"
        if name in ("AVERAGE", "AVERAGENONNULL"):
            inner = " + ".join(f"COALESCE({a}, 0)" for a in args)
            return f"(({inner}) / {len(args)}.0)"
        if name == "MEDIAN":
            return f"median({args[0]})"
        if name == "ISNULL" or name == "ISEMPTY":
            return f"({args[0]} IS NULL)"
        if name == "ISNULL":
            return f"({args[0]} IS NULL)"
        if name == "IFNULL":
            return f"coalesce({args[0]}, {args[1]})"
        if name == "SUBSTRING":
            if len(args) == 3:
                return f"substr({args[0]}, ({args[1]})+1, {args[2]})"
            return f"substr({args[0]}, ({args[1]})+1)"
        if name == "TOSTRING":
            return f"CAST({args[0]} AS VARCHAR)"
        if name == "TONUMBER":
            return f"TRY_CAST({args[0]} AS DOUBLE)"
        fn = FN.get(name, name.lower())
        return f"{fn}({', '.join(args)})"

    def parse_if(self):
        parts = []
        cond = self.expr(0)
        self.expect("kw", "THEN")
        then = self.expr(0)
        parts.append((cond, then))
        els = "NULL"
        while True:
            t = self.peek()
            if t[0] == "kw" and t[1] == "ELSEIF":
                self.nxt()
                c = self.expr(0)
                self.expect("kw", "THEN")
                th = self.expr(0)
                parts.append((c, th))
            elif t[0] == "kw" and t[1] == "ELSE":
                self.nxt()
                els = self.expr(0)
                self.expect("kw", "ENDIF")
                break
            elif t[0] == "kw" and t[1] == "ENDIF":
                self.nxt()
                break
            else:
                raise VelError("Expected ELSEIF/ELSE/ENDIF")
        whens = " ".join(f"WHEN {c} THEN {th}" for c, th in parts)
        return f"(CASE {whens} ELSE {els} END)"


def vel_to_sql(src: str, portable: bool = False, ident_quote: str = '"') -> str:
    """portable=True emits dialect-neutral SQL (no DuckDB-only TRY_CAST coercion)
    for execution on remote databases — used by the In-DB pushdown tools.
    ident_quote='`' emits MySQL-style identifier quoting."""
    if src is None or str(src).strip() == "":
        return "TRUE"
    p = _Parser(_lex(str(src)))
    p.portable = portable
    p.ident_quote = ident_quote
    return p.parse()
