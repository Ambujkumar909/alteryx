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


from contextvars import ContextVar  # noqa: E402

# Workflow constants visible to the expression being compiled:
# {"user.region": ("West", False), "engine.tempfilepath": (..., False)}
CONSTANTS: ContextVar[dict] = ContextVar("velocity_constants", default={})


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
    "UUIDCREATE", "CHARFROMINT", "REGEX_REPLACECHAR", "DECOMPOSEUNICODEFORMATCH",
    "ESCAPEXMLMETACHARACTERS", "INTTOBIN", "INTTOHEX", "CONVERTTOCODEPAGE",
    "CONVERTFROMCODEPAGE", "UNICODENORMALIZE", "SOUNDEX", "SOUNDEX_DIGITS", "URLENCODE",
    "URLENCODEUTF8", "GETENVIRONMENTVARIABLE", "READREGISTRYSTRING", "FILEADDPATHS",
    "FILEGETDIR", "FILEGETEXT", "FILEGETNAME", "FILEGETFILENAME",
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
            const = CONSTANTS.get().get(t[1].strip().lower())
            if const is not None and "." in t[1]:
                # [User.X] / [Engine.X]: Workflow Configuration constants
                val, numeric = const
                if numeric and _is_num_lit(val):
                    return val
                esc = val.replace("'", "''")
                return f"'{esc}'"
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
        if not getattr(self, "portable", False):
            sql = _ayx_call(name, args)
            if sql is not None:
                return sql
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


def _v(a: str) -> str:
    return f"CAST({a} AS VARCHAR)"


def _d(a: str) -> str:
    return f"TRY_CAST({a} AS DOUBLE)"


def _i(a: str) -> str:
    return f"CAST(trunc({_d(a)}) AS BIGINT)"


def _opt(args: list, k: int) -> str:
    return args[k] if len(args) > k else "NULL"


def _dlist(items: list) -> str:
    return "[" + ", ".join(_d(a) for a in items) + "]::DOUBLE[]"


def _numeric(a: str) -> str:
    """SQL test: is this value's type numeric (IsNumber; ToDate's day-count form)."""
    return (f"(typeof({a}) IN ('DOUBLE','FLOAT','INTEGER','BIGINT','SMALLINT','TINYINT','HUGEINT',"
            f"'UBIGINT','UINTEGER','USMALLINT','UTINYINT') OR typeof({a}) LIKE 'DECIMAL%')")


def _is_zero_lit(a: str) -> bool:
    return _unwrap(a) in ("0", "FALSE", "false")


def _ci_test(fn: str, s: str, t: str, flag: str | None) -> str:
    """Contains / StartsWith / EndsWith: case-insensitive unless the flag is 0."""
    sens = f"{fn}({_v(s)}, {_v(t)})"
    blind = f"{fn}(lower({_v(s)}), lower({_v(t)}))"
    if flag is None or (_is_num_lit(flag) and not _is_zero_lit(flag)) or _unwrap(flag) in ("TRUE", "true"):
        return blind
    if _is_zero_lit(flag):
        return sens
    return f"(CASE WHEN {_d(flag)} = 0 THEN {sens} ELSE {blind} END)"


# Alteryx formats that carry no date part parse to a Time, the rest to a DateTime.
_DATE_SPECS = _re.compile(r"%[YybBhmdejaAD]")
_TIME_SPECS = _re.compile(r"%(?:[HIklMSTXpP]|1[0-8]|[1-9])")


def _ayx_call(name: str, a: list) -> str | None:
    """Alteryx-exact function semantics (DuckDB engine only).

    Returns None for names handled by the generic path. The Python UDFs named
    ayx_* live in ayx_functions.py; each follows Designer's help-page rules."""
    n = len(a)
    s0 = _v(a[0]) if n else "NULL"
    # ---- strings
    if name in ("CONTAINS", "STARTSWITH", "ENDSWITH") and n >= 2:
        fn = {"CONTAINS": "contains", "STARTSWITH": "starts_with", "ENDSWITH": "ends_with"}[name]
        return _ci_test(fn, a[0], a[1], a[2] if n > 2 else None)
    if name == "GETLEFT":
        return f"ayx_getleft({s0}, {_v(a[1])})"
    if name == "GETRIGHT":
        return f"ayx_getright({s0}, {_v(a[1])})"
    if name == "GETPART":
        return f"ayx_getpart({s0}, {_v(a[1])}, {_d(a[2])})"
    if name == "GETWORD":
        return f"ayx_getword({s0}, {_d(a[1])})"
    if name == "COUNTWORDS":
        return f"ayx_countwords({s0})"
    if name == "FINDNTH":
        return f"ayx_findnth({s0}, {_v(a[1])}, {_d(a[2])})"
    if name == "FINDSTRING":
        return f"(strpos({s0}, {_v(a[1])}) - 1)"
    if name == "DECOMPOSEUNICODEFORMATCH":
        return f"ayx_decompose({s0})"
    if name == "MD5_ASCII":
        return f"ayx_md5_ascii({s0})"
    if name == "MD5_UNICODE":
        return f"ayx_md5_unicode({s0})"
    if name in ("MD5_UTF8", "MD5"):
        return f"md5({s0})"
    if name == "REGEX_MATCH":
        return f"ayx_regex_match({s0}, {_v(a[1])}, {_d(_opt(a, 2))})"
    if name == "REGEX_REPLACE":
        return f"ayx_regex_replace({s0}, {_v(a[1])}, {_v(a[2])}, {_d(_opt(a, 3))})"
    if name == "REGEX_COUNTMATCHES":
        return f"ayx_regex_count({s0}, {_v(a[1])}, {_d(_opt(a, 2))})"
    if name == "REPLACECHAR":
        return f"ayx_replacechar({s0}, {_v(a[1])}, {_v(a[2])})"
    if name == "REPLACEFIRST":
        return f"ayx_replacefirst({s0}, {_v(a[1])}, {_v(a[2])})"
    if name in ("LEFT", "RIGHT") and n == 2:
        # a negative length leaves the string unchanged (DuckDB would drop characters)
        return f"(CASE WHEN {_d(a[1])} < 0 THEN {s0} ELSE {name.lower()}({s0}, {_i(a[1])}) END)"
    if name == "STRSPN":
        return f"ayx_strspn({s0}, {_v(a[1])})"
    if name == "STRCSPN":
        return f"ayx_strcspn({s0}, {_v(a[1])})"
    if name == "STRIPQUOTES":
        return f"ayx_stripquotes({s0})"
    if name in ("PADLEFT", "PADRIGHT"):
        return f"ayx_{name.lower()}({s0}, {_d(a[1])}, {_v(_opt(a, 2))})"
    if name == "ISLOWERCASE":
        return f"ayx_islower({s0})"
    if name == "ISUPPERCASE":
        return f"ayx_isupper({s0})"
    if name == "TRIM" and n == 1:
        return f"trim({s0}, ' ' || chr(9) || chr(10) || chr(13))"
    if name == "TRIMLEFT" and n == 1:
        return f"ltrim({s0}, ' ' || chr(9) || chr(10) || chr(13))"
    if name == "TRIMRIGHT" and n == 1:
        return f"rtrim({s0}, ' ' || chr(9) || chr(10) || chr(13))"
    if name == "ESCAPEXMLMETACHARACTERS":
        return (f"replace(replace(replace(replace(replace({s0}, '&', '&amp;'), '\"', '&quot;'), "
                f"'''', '&apos;'), '<', '&lt;'), '>', '&gt;')")
    if name == "EQUALSTRINGS" and n == 2:
        return f"({s0} IS NOT DISTINCT FROM {_v(a[1])})"
    # ---- conversion
    if name == "BINTOINT":
        return f"ayx_bintoint({s0})"
    if name == "HEXTONUMBER":
        return f"ayx_hextonumber({s0})"
    if name == "INTTOBIN":
        return f"ayx_inttobin({_i(a[0])})"
    if name == "INTTOHEX":
        return f"ayx_inttohex({_i(a[0])})"
    if name == "CHARFROMINT":
        return f"ayx_charfromint({_d(a[0])})"
    if name == "CHARTOINT":
        return f"ayx_chartoint({s0})"
    if name == "CONVERTTOCODEPAGE":
        return f"ayx_tocodepage({s0}, {_d(a[1])})"
    if name == "CONVERTFROMCODEPAGE":
        return f"ayx_fromcodepage({s0}, {_d(a[1])})"
    if name == "UNICODENORMALIZE":
        return f"ayx_unicodenormalize({s0}, {_v(_opt(a, 1))})"
    if name == "TONUMBER" and n >= 2:
        return f"ayx_tonumber({s0}, {_d(a[1])}, {_d(_opt(a, 2))}, {_v(_opt(a, 3))})"
    if name == "TOSTRING" and n >= 3 and not (_is_num_lit(a[2]) or _unwrap(a[2]) in ("TRUE", "FALSE")):
        # the thousands / decimal separator form: ToString(x, 2, ".", ",")
        return f"ayx_tostring({_d(a[0])}, {_d(a[1])}, {_v(a[2])}, {_v(_opt(a, 3))})"
    if name == "TOSTRING" and n == 4:
        return f"ayx_tostring({_d(a[0])}, {_d(a[1])}, {_v(a[2])}, {_v(a[3])})"
    # ---- datetime
    if name in ("DATEADD", "DATETIMEADD"):
        return f"ayx_dtadd({s0}, {_d(a[1])}, {_v(a[2])})"
    if name in ("DATEDIFF", "DATETIMEDIFF"):
        return f"ayx_dtdiff({s0}, {_v(a[1])}, {_v(a[2])})"
    if name == "DATETIMETRIM":
        return f"ayx_dttrim({s0}, {_v(a[1])})"
    if name == "DATETIMESECONDS":
        return f"ayx_dtseconds({s0})"
    if name == "DATETIMEQUARTER":
        return f"ayx_dtquarter({s0}, {_d(_opt(a, 1))})"
    if name in ("DATETIMEWEEKNUM", "DATETIMEWEEK"):
        return f"ayx_dtweeknum({s0}, {_d(_opt(a, 1))})"
    if name == "DATETIMEWORKDAYS":
        return f"ayx_dtworkdays({s0}, {_v(a[1])}, {_d(_opt(a, 2))})"
    if name == "DATETIMETOUTC":
        return f"ayx_dttoutc({s0}, {_v(_opt(a, 1))})"
    if name == "DATETIMETOLOCAL":
        return f"ayx_dttolocal({s0}, {_v(_opt(a, 1))})"
    if name == "DATETIMEFIRSTOFMONTH":
        return "CAST(date_trunc('month', now()) AS TIMESTAMP)"
    if name == "DATETIMELASTOFMONTH":
        return "(CAST(last_day(now()) AS TIMESTAMP) + INTERVAL '23:59:59')"
    if name in ("DATETIMESTART", "DATETIMENOWPRECISE"):
        return "CAST(now() AS TIMESTAMP)"
    if name in ("NOW", "DATETIMENOW"):
        return "CAST(now() AS TIMESTAMP)" if n == 0 else f"ayx_dttolocal(CAST(CAST(now() AS TIMESTAMP) AS VARCHAR), {_v(a[0])})"
    if name == "DATETIMEFORMAT":
        return f"ayx_dtformat({s0}, {_v(a[1])}, {_v(_opt(a, 2))}, {_v(_opt(a, 3))})"
    if name == "DATETIMEPARSE":
        call = f"ayx_dtparse_text({s0}, {_v(a[1])}, {_v(_opt(a, 2))}, {_v(_opt(a, 3))})"
        # Designer returns a Date when the format has no time part, a Time when it
        # has no date part, else a DateTime (confirmed against a Designer run).
        fmt = _unwrap(a[1])
        if fmt.startswith("'"):
            has_date, has_time = _DATE_SPECS.search(fmt), _TIME_SPECS.search(fmt)
            if has_date and not has_time:
                return f"TRY_CAST({call} AS DATE)"
            if has_time and not has_date:
                return f"TRY_CAST({call} AS TIME)"
        return f"TRY_CAST({call} AS TIMESTAMP)"
    if name in ("TODATE", "TODATETIME"):
        # a number is a day count from 1899-12-30 (the fraction is the time of day)
        fn = "ayx_todate" if name == "TODATE" else "ayx_todatetime"
        return f"(CASE WHEN {_numeric(a[0])} THEN {fn}_n({_d(a[0])}) ELSE {fn}({s0}) END)"
    # ---- math
    if name == "ROUND" and n == 2:
        # Alteryx: scale by 1/mult, round halves UP (Round(-1.5, 1) = -1), scale back.
        # Multiplying by the inverse keeps Round(1.25, 0.1) = 1.3 (1.25 * 10 is exact)
        # without nudging float sums like 720020.4999999 up to the next whole number.
        q = f"({_d(a[0])} * (1.0 / ({_d(a[1])})))"
        return f"round(floor({q} + 0.5) * ({_d(a[1])}), 10)"
    if name in ("CEIL", "CEILING", "FLOOR") and n == 2:
        # plain float division, like Designer: FLOOR(0.3, 0.1) = 0.2 because 0.3/0.1 = 2.999...
        fn = "floor" if name == "FLOOR" else "ceil"
        return f"round({fn}({_d(a[0])} / ({_d(a[1])})) * ({_d(a[1])}), 10)"
    if name == "MOD" and n == 2:
        # integer operation: both sides truncated; a divisor that truncates to 0 gives Null
        return f"(CASE WHEN {_i(a[1])} = 0 THEN NULL ELSE {_i(a[0])} % {_i(a[1])} END)"
    if name == "RANDINT":
        return f"CAST(floor(random() * ({_d(a[0])} + 1)) AS BIGINT)"
    if name == "AVERAGENONNULL":
        return f"list_avg({_dlist(a)})"
    if name == "MEDIAN":
        return f"list_median({_dlist(a)})"
    if name == "DISTANCE":
        return f"ayx_distance({', '.join(_d(x) for x in a)})"
    if name == "SMARTROUND":
        return f"ayx_smartround({_d(a[0])})"
    if name == "BOUND":
        return f"(CASE WHEN {a[0]} < {a[1]} THEN {a[1]} WHEN {a[0]} > {a[2]} THEN {a[2]} ELSE {a[0]} END)"
    if name == "BETWEEN" and n == 3:
        if any(_unwrap(x).startswith("'") for x in a):
            return f"(lower({_v(a[0])}) BETWEEN lower({_v(a[1])}) AND lower({_v(a[2])}))"
        return f"({a[0]} BETWEEN {a[1]} AND {a[2]})"
    if name == "MAXIDX":
        return f"(list_position({_dlist(a)}, list_max({_dlist(a)})) - 1)"
    if name == "MINIDX":
        return f"(list_position({_dlist(a)}, list_min({_dlist(a)})) - 1)"
    if name == "TOPNIDX":
        return f"ayx_topnidx({_d(a[0])}, {_dlist(a[1:])})"
    if name == "GETVAL":
        return f"[{', '.join(a[1:])}][{_i(a[0])} + 1]"
    if name == "RANGEMEDIAN":
        return f"ayx_rangemedian({_dlist(a)})"
    # ---- bitwise (64-bit two's complement integers)
    if name == "BINARYAND":
        return f"({_i(a[0])} & {_i(a[1])})"
    if name == "BINARYOR":
        return f"({_i(a[0])} | {_i(a[1])})"
    if name == "BINARYXOR":
        return f"xor({_i(a[0])}, {_i(a[1])})"
    if name == "BINARYNOT":
        return f"(~{_i(a[0])})"
    if name == "SHIFTLEFT":
        return f"ayx_shiftleft({_d(a[0])}, {_d(a[1])})"
    if name == "SHIFTRIGHT":
        return f"ayx_shiftright({_d(a[0])}, {_d(a[1])})"
    # ---- tests
    if name == "ISEMPTY":
        return f"({a[0]} IS NULL OR {s0} = '')"
    if name == "ISINTEGER":
        return f"coalesce({_d(a[0])} = trunc({_d(a[0])}), FALSE)"
    if name == "ISNUMBER":
        return _numeric(a[0])
    if name == "ISSTRING":
        return f"(typeof({a[0]}) = 'VARCHAR')"
    if name == "ISSPATIALOBJ":
        return f"(typeof({a[0]}) = 'GEOMETRY')"
    if name == "COMPAREDICTIONARY":
        return f"ayx_comparedictionary({s0}, {_v(a[1])})"
    if name == "COMPAREDIGITS":
        return f"ayx_comparedigits({_d(a[0])}, {_d(a[1])}, {_d(a[2])})"
    if name == "COMPAREEPSILON":
        return f"(abs({_d(a[0])} - {_d(a[1])}) <= {_d(a[2])})"
    # ---- specialized
    if name in ("SOUNDEX", "SOUNDEX_DIGITS"):
        return f"ayx_{name.lower()}({s0})"
    if name == "URLENCODE":
        return f"ayx_urlencode({s0})"
    if name == "URLENCODEUTF8":
        return f"ayx_urlencode_utf8({s0})"
    if name == "GETENVIRONMENTVARIABLE":
        return f"ayx_env({s0})"
    if name == "READREGISTRYSTRING":
        return _opt(a, 2) if n > 2 else "''"  # no Windows registry on the engine host
    if name == "MESSAGE" and n == 3:
        return a[2]  # the returnValue; the message itself is surfaced by the Formula tool
    # ---- files
    if name == "FILEADDPATHS":
        return f"ayx_fileaddpaths({s0}, {_v(a[1])})"
    if name in ("FILEGETDIR", "FILEGETEXT", "FILEEXISTS"):
        return f"ayx_{name.lower()}({s0})"
    if name in ("FILEGETNAME", "FILEGETFILENAME"):
        return f"ayx_filegetname({s0})"
    # ---- finance
    fin5 = {"FINANCEFV": "ayx_fv", "FINANCEPV": "ayx_pv", "FINANCEPMT": "ayx_pmt",
            "FINANCENPER": "ayx_nper", "FINANCERATE": "ayx_rate"}
    if name in fin5:
        full = (a + ["0"] * 5)[:5]
        return f"{fin5[name]}({', '.join(_d(x) for x in full)})"
    if name == "FINANCECAGR":
        return f"(pow({_d(a[1])} / {_d(a[0])}, 1.0 / {_d(a[2])}) - 1)"
    if name == "FINANCEEFFECTIVERATE":
        return f"(pow(1 + {_d(a[0])} / {_d(a[1])}, {_d(a[1])}) - 1)"
    if name == "FINANCENOMINALRATE":
        return f"({_d(a[1])} * (pow(1 + {_d(a[0])}, 1.0 / {_d(a[1])}) - 1))"
    if name == "FINANCENPV":
        return f"ayx_npv({_d(a[0])}, {_dlist(a[1:])})"
    if name == "FINANCEIRR":
        return f"ayx_irr({_dlist(a)})"
    if name == "FINANCEMIRR":
        return f"ayx_mirr({_d(a[0])}, {_d(a[1])}, {_dlist(a[2:])})"
    if name == "FINANCEFVSCHEDULE":
        return f"ayx_fvschedule({_d(a[0])}, {_dlist(a[1:])})"

    def vals_dates(rest):
        return _dlist(rest[0::2]), "[" + ", ".join(_v(x) for x in rest[1::2]) + "]::VARCHAR[]"
    if name == "FINANCEXIRR":
        v, d = vals_dates(a)
        return f"ayx_xirr({v}, {d})"
    if name == "FINANCEXNPV":
        v, d = vals_dates(a[1:])
        return f"ayx_xnpv({_d(a[0])}, {v}, {d})"
    if name == "FINANCEMXIRR":
        v, d = vals_dates(a[2:])
        return f"ayx_mxirr({_d(a[0])}, {_d(a[1])}, {v}, {d})"
    return None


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
