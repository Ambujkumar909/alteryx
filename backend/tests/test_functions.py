"""Formula functions vs Alteryx — every example printed on Designer's help pages.

Source of each case: bin/RuntimeData/HtmlAssets/help.alteryx.com/AlteryxCurrent/en/
designer/functions/<group>.html in the local Alteryx install. The expression goes
through Velocity's real compiler (vel_to_sql) and runs on DuckDB with the ayx_*
UDFs, so this needs only `pip install duckdb` — not the Docker engine.

    python backend/tests/test_functions.py
"""
import datetime as dt
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import duckdb  # noqa: E402

from app import ayx_functions  # noqa: E402
from app.udfs import register_udfs  # noqa: E402
from app.vel import vel_to_sql  # noqa: E402

CON = duckdb.connect()
register_udfs(CON)
ayx_functions.register(CON)

NULL = object()  # expected Null

# (help page, expression, expected)  — expected exactly as the help page prints it
CASES = [
    # string-functions.html
    ("string", "Contains('123ABC', 'ABC')", True),
    ("string", "Contains('123ABC', 'abc')", True),
    ("string", "Contains('123ABC', 'abc', 0)", False),
    ("string", 'CountWords("Basic Variables Households")', 3),
    ("string", 'CountWords("Basic Variables Age:Female (Pop)Age 1")', 5),
    ("string", 'DecomposeUnicodeForMatch("Prénoms français")', "prenoms francais"),
    ("string", "EndsWith('123ABC', 'ABC')", True),
    ("string", "EndsWith('123ABC', 'abc')", True),
    ("string", "EndsWith('123ABC', 'abc', 0)", False),
    ("string", 'FindNth("Hello World","o",2)', 7),
    ("string", 'FindNth("Hello World","World",1)', 6),
    ("string", 'FindNth("Hello World","o",1.8)', 7),
    ("string", 'FindNth("Hello World","world",1)', -1),
    ("string", 'FindNth("Hello World","l",0)', -1),
    ("string", 'FindNth("Hello World","l",-1)', -1),
    ("string", 'FindNth("Hello World", Null(), 1)', -1),
    ("string", 'FindString("John Smith", "John")', 0),
    ("string", 'FindString("Michael John Smith", "John")', 8),
    ("string", 'FindString("David Smith", "John")', -1),
    ("string", 'GetLeft("Automated Analytics for All", " ")', "Automated"),
    ("string", 'GetLeft("Enable fast, confident decisions across the enterprise.", ",")', "Enable fast"),
    ("string", 'GetLeft("Automated Analytics for All", "for")', "Aut"),
    ("string", 'GetLeft("Automated Analytics for All", "fOr")', "Automated Analytics "),
    ("string", 'GetPart("Automated Analytics for All", " ", 1)', "Analytics"),
    ("string", 'GetPart("Automated Analytics for All", " ", 0)', "Automated"),
    ("string", 'GetPart("Enable fast, confident decisions across the enterprise.", ", ", 5)', "across"),
    ("string", 'GetPart("January 1, 2023", " ", 2)', "2023"),
    ("string", 'GetRight("Automated Analytics for All", " ")', "Analytics for All"),
    ("string", 'GetRight("Enable fast, confident decisions across the enterprise.", ",")',
     " confident decisions across the enterprise."),
    ("string", 'GetRight("Automated Analytics for All", "for")', "mated Analytics for All"),
    # The page prints " or All", contradicting its own GetLeft example (the split is at
    # the first of f/O/r — the "f" — giving "Automated Analytics " | "or All").
    ("string", 'GetRight("Automated Analytics for All", "fOr")', "or All"),
    ("string", 'GetWord("Basic Variables Households", 0)', "Basic"),
    ("string", 'GetWord("Basic Variables Households", 1)', "Variables"),
    ("string", 'Left("92688", 3)', "926"),
    ("string", 'Left("92688", -1)', "92688"),
    ("string", 'Length("92688")', 5),
    ("string", 'LowerCase("M1P 1G6")', "m1p 1g6"),
    ("string", 'Md5_Ascii("Lá")', "0c0ee86cc87d87125ad8923562be952e"),
    # The page's input shows a space, but the bytes it hashes (4C E1 3F) have none.
    ("string", 'Md5_Ascii("Lá☢")', "a5a308ab19acf900efea8fc7b5b77b4d"),
    ("string", 'Md5_Unicode("Lá")', "aa9969dfcca04249842cc457e5b3dd01"),
    ("string", 'Md5_Utf8("Lá")', "68f00289dc3be140b1dfd4e031d733f1"),
    ("string", 'PadLeft("M", 4, "x")', "xxxM"),
    ("string", 'PadRight("M", 4, "x")', "Mxxx"),
    ("string", 'REGEX_Match("123-45-6789", "\\d{3}-\\d{2}-\\d{4}")', True),
    ("string", 'REGEX_Replace("Don\'t reveal your Social Security number, 123-45-6789","\\d{3}-\\d{2}-\\d{4}", "CLASSIFIED")',
     "Don't reveal your Social Security number, CLASSIFIED"),
    ("string", 'REGEX_Replace("Change all domain names from alteryx@Alteryx.com","@.*\\.", "@extendthereach.")',
     "Change all domain names from alteryx@extendthereach.com"),
    ("string", 'REGEX_Replace("25 test","(\\d+)\\s.*","$1")', "25"),
    ("string", 'Replace("Good judgment comes from experience", "experience", "awareness")',
     "Good judgment comes from awareness"),
    ("string", 'ReplaceChar("abcdefb", "b", "_")', "a_cdef_"),
    ("string", 'ReplaceChar("@a#b%c", "@,#,%", "_")', "_a_b_c"),
    ("string", 'ReplaceFirst("abcdefb", "b", "_")', "a_cdefb"),
    ("string", 'ReverseString("abcdefb")', "bfedcba"),
    ("string", 'Right("92688", 3)', "688"),
    ("string", "StartsWith('ABC123', 'ABC')", True),
    ("string", "StartsWith('ABC123', 'abc')", True),
    ("string", "StartsWith('ABC123', 'abc', 0)", False),
    ("string", 'STRCSPN("Bob\'s Amaco", "~!@#$%^&*\'()")', 3),
    ("string", 'StripQuotes("Hello there")', "Hello there"),
    ("string", 'StripQuotes("\'Hello there,\' she said.")', "'Hello there,' she said."),
    ("string", 'STRSPN("3034408896x105", "0123456789")', 10),
    ("string", 'Substring("949-222-4356", 4, 8)', "222-4356"),
    ("string", 'Substring("949-222-4356", 4, 6)', "222-43"),
    ("string", 'Substring("949-222-4356", 4)', "222-4356"),
    ("string", 'TitleCase("john smith")', "John Smith"),
    ("string", 'Trim("!see instructions!!!", "!")', "see instructions"),
    ("string", 'Trim(" Test123 ")', "Test123"),
    ("string", 'TrimLeft("** special invitation ", " *")', "special invitation "),
    ("string", 'TrimRight("John Smith ")', "John Smith"),
    ("string", 'TrimRight("John Smith**","*")', "John Smith"),
    ("string", 'Uppercase("John Smith")', "JOHN SMITH"),
    # test-functions.html
    ("test", 'CompareDictionary("apples","bananas")', -1),
    ("test", 'CompareDictionary("APPLES","bananas")', -1),
    ("test", 'CompareDictionary("apples","BANANAS")', -1),
    ("test", 'CompareDictionary("Cherries","Bananas")', 1),
    ("test", 'CompareDictionary("Bananas","bananas")', 0),
    ("test", 'CompareDictionary("2","10")', -1),
    ("test", 'CompareDictionary("minus -2","minus -10")', 1),
    ("test", 'CompareDictionary("minus-2","minus-10")', -1),
    ("test", 'CompareDictionary("pi 3.14","pi 6.28e-1")', 1),
    ("test", 'CompareDictionary("12.00","12.0")', 1),
    ("test", 'CompareDictionary("a", "À")', -1),
    ("test", 'CompareDictionary("n","ñ")', -1),
    ("test", 'CompareDictionary("o","ñ")', -1),
    ("test", 'CompareDictionary("ñ","Ñ")', 0),
    ("test", "CompareDigits(12345, 12444, 3)", True),
    ("test", "CompareDigits(12345, 12445, 3)", False),
    ("test", "CompareDigits(12.345, 12.347, 3)", True),
    ("test", "CompareDigits(12.345, 12.435, 3)", True),
    ("test", "CompareDigits(.91234, .91334, 3)", False),
    ("test", "CompareEpsilon(123.456789101112, 123.456789101114, 0.0001)", True),
    ("test", "CompareEpsilon(123.456, 123.456789101112, 0.0001)", False),
    ("test", "EqualStrings('Hello','Hello')", True),
    ("test", "EqualStrings('Hello','hello')", False),
    ("test", "EqualStrings('Happy 10th birthday!', 'Happy 10th birthday')", False),
    ("test", "EqualStrings('Hello','')", False),
    ("test", "EqualStrings('Hello', Null())", False),
    ("test", "EqualStrings(Null(), Null())", True),
    ("test", 'IsEmpty("")', True),
    ("test", "IsEmpty(Null())", True),
    ("test", 'IsEmpty("John")', False),
    ("test", 'IsInteger("1")', True),
    ("test", 'IsInteger("1.23")', False),
    ("test", 'IsInteger("B")', False),
    ("test", "IsLowerCase('nicole')", True),
    ("test", "IsLowerCase('happy birthday!')", True),
    ("test", "IsLowerCase('niCOLE')", False),
    ("test", "IsLowerCase('2023')", False),
    ("test", "IsLowerCase(Null())", False),
    ("test", "IsLowerCase(' ')", False),
    ("test", "IsUpperCase('NICOLE')", True),
    ("test", "IsUpperCase('HAPPY BIRTHDAY!')", True),
    ("test", "IsUpperCase('NicOLE')", False),
    ("test", "IsUpperCase('2023')", False),
    ("test", "IsNull(Null())", True),
    ("test", "IsNumber(5)", True),
    ("test", "IsString('a')", True),
    ("test", "IsNumber('a')", False),
    # conversion-functions.html
    ("conversion", 'BinToInt("101010101")', 341),
    ("conversion", 'BinToInt("11111111111111111111111111111011")', -5),
    ("conversion", 'BinToInt("-111")', -7),
    ("conversion", 'BinToInt("+111")', 7),
    ("conversion", "CharFromInt(66)", "B"),
    ("conversion", "CharFromInt(169)", "©"),
    ("conversion", "CharFromInt(1071)", "Я"),
    ("conversion", "CharFromInt(127944)", "🏈"),
    ("conversion", "CharFromInt(0)", NULL),
    ("conversion", "CharFromInt(55300)", NULL),
    ("conversion", 'CharToInt("B")', 66),
    ("conversion", 'CharToInt("©")', 169),
    ("conversion", 'CharToInt("Я")', 1071),
    ("conversion", 'HexToNumber("7FFFFFFFFFFFFFFA")', 9223372036854775802),
    ("conversion", 'HexToNumber("FFFFFFFFFFFFFFFA")', -6),
    ("conversion", 'HexToNumber("FFFFFFFFFFFFFFFB")', -5),
    ("conversion", "IntToBin(5)", "101"),
    ("conversion", "IntToHex(255)", "FF"),
    ("conversion", "TODEGREES(0)", 0),
    ("conversion", "TODEGREES(1)", 57.29578),
    ("conversion", "TODEGREES(2.5)", 143.239449),
    ("conversion", "TORADIANS(1)", 0.017453),
    ("conversion", "TORADIANS(2.5)", 0.043633),
    ("conversion", 'ToNumber("878")', 878),
    ("conversion", 'ToNumber("4.256411411E9")', 4256411411.0),
    ("conversion", 'ToNumber("Number", 1, 0)', 0),
    ("conversion", 'ToNumber("Number", 1, 1)', NULL),
    ("conversion", 'ToNumber("123456,789", 1, 1, ",")', 123456.789),
    ("conversion", 'ToNumber("123.456,789", 1, 1, ",")', 123456.789),
    ("conversion", 'ToNumber("June 2022", 1)', 0),
    ("conversion", 'ToNumber("2022 June", 1)', 2022),
    ("conversion", 'ToNumber("6/1/2022", 1)', 6),
    ("conversion", 'ToNumber("2022 5:00:00", 1)', 20225),
    ("conversion", "ToString(10, 0)", "10"),
    ("conversion", "ToString(10.4, 2)", "10.40"),
    ("conversion", "ToString(100.4, 2)", "100.40"),
    ("conversion", "ToString(1000.4, 2, 1)", "1,000.40"),
    ("conversion", 'ToString(123456.789, 3, 1, ",")', "123.456,789"),
    ("conversion", 'ToString(123456.789, 3, 0, ",")', "123456,789"),
    ("conversion", 'ToString(1234567.89, 2, ".", ",")', "1.234.567,89"),
    ("conversion", 'ToString(1234567.89, 2, " ", ",")', "1 234 567,89"),
    ("conversion", "ToString(1234567.89, 2, \"'\", \",\")", "1'234'567,89"),
    ("conversion", 'UnicodeNormalize("e\u0301", "NFC")', "\u00e9"),
    # datetime-functions.html
    ("datetime", 'DateTimeAdd("2016-01-30", 1, "month")', "2016-02-29 00:00:00"),
    ("datetime", 'DateTimeAdd("2016-03-30", -1, "month")', "2016-02-29 00:00:00"),
    ("datetime", 'DateTimeAdd("2016-03-30 01:02:03.000000", 495, "microseconds")', "2016-03-30 01:02:03.000495"),
    ("datetime", 'DateTimeAdd("2016-01-01", 2, "yea")', "2018-01-01 00:00:00"),
    ("datetime", 'DateTimeAdd("2016-01-01 10:00:00", 90, "min")', "2016-01-01 11:30:00"),
    ("datetime", 'DateTimeDay("2017-03-24 11:43:23")', 24),
    ("datetime", 'DateTimeDiff("2024-01-18", "2024-01-15", "days")', 3),
    ("datetime", 'DateTimeDiff("2016-02-15 00:00:00", "2016-01-15 00:00:01", "Months")', 1),
    ("datetime", 'DateTimeDiff("2012-02-29","2011-03-01","years")', 0),
    ("datetime", 'DateTimeDiff("2016-02-14", "2016-01-15", "Months")', 0),
    ("datetime", 'DateTimeDiff("2016-02-14 23:59:59", "2016-01-15 00:00:00", "Months")', 0),
    ("datetime", "DateTimeDiff('2017-02-28', '2016-02-29', 'Months')", 11),
    ("datetime", "DateTimeDiff('2017-02-28 00:59:59.28139502', '2017-02-28 00:59:59.12383125', 'msecs')", 157),
    ("datetime", "DateTimeDiff('2016-01-01 00:59:59', '2016-01-01 00:00:00', 'Hours')", 0),
    ("datetime", "DateTimeDiff('2016-01-01 23:59:59', '2016-01-01 00:00:00', 'Days')", 0),
    ("datetime", "DateTimeFormat('2008-04-22',\"%d-%m-%Y\")", "22-04-2008"),
    ("datetime", "DateTimeFormat('2020-07-14',\"%A\",\"Spanish\")", "martes"),
    ("datetime", "DateTimeFormat('11:59:57.890994389','%H:%M:%S.%5')", "11:59:57.89099"),
    ("datetime", "DateTimeFormat('11:59:57.99','%H:%M:%S,%3')", "11:59:57,990"),
    ("datetime", "DateTimeFormat('2024-03-10 01:00:00', '%b %d, %y %T %Z', '', 'ET')", "Mar 10, 24 01:00:00 ET"),
    ("datetime", 'DateTimeHour("2017-03-24 11:43:23")', 11),
    ("datetime", 'DateTimeHour("2017-03-24")', 0),
    ("datetime", 'DateTimeMinutes("2017-03-24 11:43:23")', 43),
    ("datetime", 'DateTimeMonth("2017-03-24 11:43:23")', 3),
    ("datetime", 'DateTimeMonth("11:43:23")', NULL),
    # Designer returns a Date (no time part) when the format has no time specifiers.
    ("datetime", 'DateTimeParse("2016/28-03","%Y/%d-%m")', "2016-03-28"),
    ("datetime", "DateTimeParse('mardi 14 juillet 2020', '%A %d %B %Y', 'Français')", "2020-07-14"),
    ("datetime", "DateTimeParse('Oct 4, 22 11:59:57.99', '%b %d, %y %H:%M:%S.%3')", "2022-10-04 11:59:57.990"),
    ("datetime", "DateTimeParse('Oct 4, 22 11:59:57.99', '%b %d, %y %H:%M:%S,%3')", NULL),
    ("datetime", 'DateTimeParse("01.04.2025","%d.%m.%Y")', "2025-04-01"),
    ("datetime", 'DateTimeParse("3/4/2025","%d/%m/%Y")', "2025-04-03"),
    ("datetime", 'DateTimeParse("3-4-2025","%d/%m/%Y")', "2025-04-03"),
    ("datetime", 'DateTimeParse("SEPT. 5 2024","%b %d %Y")', "2024-09-05"),
    ("datetime", 'DateTimeQuarter("2023-01-03")', 1),
    ("datetime", 'DateTimeQuarter("2023-05-03", 1)', 2),
    ("datetime", 'DateTimeQuarter("2023-05-03", 7)', 4),
    ("datetime", 'DateTimeQuarter("2023-05-03 12:04:55", 7)', 4),
    ("datetime", 'DateTimeQuarter("2023-01-03", 13)', NULL),
    ("datetime", 'DateTimeQuarter("2023-01-03", 0)', NULL),
    ("datetime", 'DateTimeQuarter("12:00:55")', NULL),
    ("datetime", "DateTimeSeconds('11:59:57.99')", 57.99),
    ("datetime", "DateTimeSeconds('11:59:57')", 57),
    ("datetime", 'DateTimeTrim("2016-12-07 16:03:00","year")', "2016-01-01 00:00:00"),
    ("datetime", "DateTimeTrim('2016-12-07 11:59:57.99','msec')", "2016-12-07 11:59:57.990"),
    ("datetime", 'DateTimeTrim("2016-12-07 16:03:00","lastofmonth")', "2016-12-31 23:59:59"),
    ("datetime", 'DateTimeWeekNum("2023-01-03")', 1),
    ("datetime", 'DateTimeWeekNum("2023-01-03", 0)', NULL),
    ("datetime", 'DateTimeWeekNum("2023-01-23", 4)', 4),
    ("datetime", 'DateTimeWeekNum("2023-01-08", 6.8)', 2),
    ("datetime", 'DateTimeWorkDays("2024-01-02", "2024-01-04", 1)', 3),
    ("datetime", 'DateTimeWorkDays("2024-01-02", "2024-01-04", 4)', 2),
    ("datetime", 'DateTimeWorkDays("2024-01-02", "2024-01-04", 3.8)', 3),
    ("datetime", 'DateTimeWorkDays("2024-01-04", "2024-01-02", 1)', -3),
    ("datetime", 'DateTimeYear("2017-03-24 11:43:23")', 2017),
    ("datetime", "DateTimeToUTC('2024-08-15 09:00:00.123', 'America/New_York')", "2024-08-15 13:00:00.123"),
    ("datetime", "DateTimeToLocal('2024-08-15 09:00:00.123', 'America/New_York')", "2024-08-15 05:00:00.123"),
    ("datetime", "ToDate('2020-10-31')", "2020-10-31"),
    ("datetime", "ToDate(7000)", "1919-03-01"),
    ("datetime", "ToDate('2020-10-31 12:00:00')", "2020-10-31"),
    ("datetime", "ToDate(1.5)", "1899-12-31"),
    ("datetime", "ToDateTime('2020-10-31')", "2020-10-31 00:00:00"),
    ("datetime", "ToDateTime(7000.354167)", "1919-03-01 08:30:00"),
    ("datetime", "ToDateTime('2020-10-31 12:00:00')", "2020-10-31 12:00:00"),
    # math-functions.html
    ("math", "ABS(32)", 32), ("math", "ABS(-32)", 32),
    ("math", "ACOS(0.5)", 1.047198), ("math", "ASIN(0.5)", 0.523599), ("math", "ATAN(0.8)", 0.674741),
    ("math", "ATAN2(4, -3)", 2.2143),
    ("math", "Average(20,30,55)", 35),
    ("math", "AVERAGENONNULL(Null(), 1, 1)", 1),
    ("math", "AVERAGENONNULL(Null(), 1, 2, 3)", 2),
    ("math", "AVERAGENONNULL(Null(), 1, 2, 2)", 1.666666666666667),
    ("math", "AVERAGENONNULL(Null(), Null(), Null())", NULL),
    ("math", "CEIL(9.567)", 10), ("math", "CEIL(123.456, 10)", 130), ("math", "CEIL(-110, 100)", -100),
    ("math", "CEIL(123, Null())", NULL), ("math", "CEIL(9.123, 0.01)", 9.13), ("math", "CEIL(7, 5)", 10),
    ("math", "COS(1)", 0.54030230586814), ("math", "COSH(1)", 1.54308063481524),
    ("math", "DISTANCE(42, -90, 43, -80)", 513.473706),
    ("math", "FACTORIAL(0)", 1), ("math", "FACTORIAL(5)", 120), ("math", "FACTORIAL(8)", 40320),
    ("math", "FLOOR(4.567)", 4), ("math", "FLOOR(4.567, 0.01)", 4.56), ("math", "FLOOR(-15.75, 0.1)", -15.8),
    ("math", "FLOOR(Null(), 10)", NULL), ("math", "FLOOR(13, 5)", 10),
    ("math", "LOG(1)", 0), ("math", "LOG(14)", 2.639057), ("math", "LOG10(14)", 1.146128),
    ("math", "Median(5, 4, 3, 7, 6)", 5),
    ("math", "MOD(6,4)", 2), ("math", "MOD(6,-4)", 2), ("math", "MOD(-6,4)", -2), ("math", "MOD(-6,-4)", -2),
    ("math", "MOD(6,.4)", NULL),
    ("math", "PI()", 3.141593), ("math", "POW(2, 3)", 8),
    ("math", "Round(55.34, 2)", 56), ("math", "Round(39.88, 10)", 40), ("math", "Round(41.1, 10)", 40),
    ("math", "Round(1.25, 0.1)", 1.3), ("math", "Round(1.227, 0.01)", 1.23), ("math", "Round(-25, -10)", -30),
    ("math", "Round(-25, 10)", -20), ("math", "Round(-1.5, 1)", -1), ("math", "Round(15, 10)", 20),
    ("math", "Round(-15, 10)", -10), ("math", "Round(15, -10)", 10), ("math", "Round(-15, -10)", -20),
    # Not on the help page: float sums from real workbooks (Performa) must not be
    # nudged across the half. These also go to Designer via the truth workflow.
    ("math", "Round(720020.4999999999, 1)", 720020),
    ("math", "Round(-26302.5, 1)", -26302),
    ("math", "CEIL(1.1, 0.1)", 1.1),
    ("math", "FLOOR(0.3, 0.1)", 0.2),  # Designer: plain float division, 0.3/0.1 = 2.999...
    ("math", "SIN(90)", 0.893996663600558), ("math", "SQRT(100)", 10), ("math", "TAN(1)", 1.5574077246549),
    ("math", "TANH(90)", 1),
    # math--bitwise-functions.html
    ("bitwise", "BinaryAnd(1,1)", 1), ("bitwise", "BinaryAnd(1,0)", 0), ("bitwise", "BinaryAnd(12,6)", 4),
    ("bitwise", "BinaryAnd(12.99, 6.99)", 4), ("bitwise", "BinaryAnd(-12, 6.99)", 4),
    ("bitwise", "BinaryNot(6)", -7), ("bitwise", "BinaryNot(2)", -3), ("bitwise", "BinaryNot(-1)", 0),
    ("bitwise", "BinaryNot(0)", -1),
    ("bitwise", "BinaryOr(6,6)", 6), ("bitwise", "BinaryOr(6,2)", 6), ("bitwise", "BinaryOr(4,2)", 6),
    ("bitwise", "BinaryOr(12,6)", 14),
    ("bitwise", "BinaryXOr(6,6)", 0), ("bitwise", "BinaryXOr(6,2)", 4), ("bitwise", "BinaryXOr(6,12)", 10),
    ("bitwise", "ShiftLeft(pow(2,62),1)", -(2 ** 63)), ("bitwise", "ShiftRight(1,1)", 0),
    ("bitwise", "ShiftRight(-1,1)", -1),  # Designer run: arithmetic shift (help page says Int64 max)
    # min-max-functions.html
    ("minmax", "BETWEEN(2, 2, 4)", True), ("minmax", "BETWEEN(4.56, 4.4, 4.5)", False),
    ("minmax", 'BETWEEN("2022-10-31", "2021-01-01", "2021-12-31")', False),
    ("minmax", 'BETWEEN("cat", "CAT", "dog")', True),
    ("minmax", "NOT BETWEEN(5, 1, 10)", False),
    ("minmax", "Bound(6,1,5)", 5), ("minmax", "Bound(3,1,5)", 3),
    ("minmax", "Max(15, 180, 7, 13, 45, 2, 13)", 180), ("minmax", "MaxIDX(15,180,7,13,45,2,13)", 1),
    ("minmax", "Min(15, 180, 7, 13, 45, 2, 13)", 2), ("minmax", "MinIDX(15, 180, 7, 13, 45, 2, 13)", 5),
    # conditional-functions.html
    ("conditional", 'IF 1==1 THEN "Gold" ELSE "Other" ENDIF', "Gold"),
    ("conditional", 'IF 2==1 THEN "Gold" ELSEIF 2==2 THEN "Silver" ELSE "Other" ENDIF', "Silver"),
    # Designer (AMP) rejects lowercase `true` / `null` literals: "Unknown variable".
    ("conditional", 'IIF(1=1, "Send flyer", "Send documentation")', "Send flyer"),
    ("conditional", 'Switch("Silver", Null(), "Gold",1,"Silver",2,"Bronze", 3)', 2),
    ("conditional", 'Switch("Other", Null(), "Gold",1,"Silver",2)', NULL),
    # specialized-functions.html
    # Designer rejects a Null() after a string value ("must all be the same type"),
    # though the help page shows one; a leading Null() is accepted.
    ("specialized", 'Coalesce(Null(), "oranges", "apples", "grapes")', "oranges"),
    ("specialized", 'Coalesce("1", "2", "3")', "1"),
    ("specialized", "Coalesce(Null(), Null(), Null())", NULL),
    ("specialized", 'EscapeXMLMetacharacters("2>1&1<2")', "2&gt;1&amp;1&lt;2"),
    ("specialized", 'GetVal(1, "a", "b", "c")', "b"),
    ("specialized", 'Message(5, "Invalid time in DateTime", "False")', "False"),
    ("specialized", "NULL()", NULL),
    ("specialized", 'Soundex("Lauren")', "L650"), ("specialized", 'Soundex("Patrick")', "P362"),
    ("specialized", 'Soundex_Digits("3825 Iris")', "3825"), ("specialized", 'Soundex_Digits("55555 Main")', "5555"),
    ("specialized", 'Soundex_Digits("14L Broadway")', "14"),
    ("specialized", 'Soundex_Digits("Commerce Street")', "C562"),
    ("specialized", 'Soundex_Digits("L Street")', "L236"),
    ("specialized", "TOPNIDX(1, 6, 5, 7)", 0), ("specialized", "TOPNIDX(1, 4, 5, 7)", 1),
    ("specialized", "TOPNIDX(1, 9, 5, 7)", 2), ("specialized", "TOPNIDX(1, Null(), 5, 7)", 1),
    ("specialized", 'UrlEncode("C:\\temp\\Alteryx URL Encode")', "C:/temp/Alteryx%20URL%20Encode"),
    ("specialized", 'UrlEncodeUTF8("C:\\temp\\Alteryx URL Encode")', "C%3A%5Ctemp%5CAlteryx%20URL%20Encode"),
    ("specialized", 'GetEnvironmentVariable("PATH")', NULL),  # server secrets stay hidden
    # file-functions.html
    ("file", 'FileAddPaths("C:\\Temp", "Data\\file.csv")', "C:\\Temp\\Data\\file.csv"),
    # Designer keeps the trailing separator (the help page drops it).
    ("file", 'FileGetDir("C:\\Temp\\Data\\file.csv")', "C:\\Temp\\Data\\"),
    ("file", 'FileGetDir("C:\\Temp\\Data")', "C:\\Temp\\"),
    ("file", 'FileGetExt("C:\\Temp\\Data\\file.csv")', ".csv"),
    ("file", 'FileGetExt("C:\\Temp\\Data")', ""),
    ("file", 'FileGetFileName("C:\\Temp\\Data\\file.csv")', "file"),
    # The help page writes FileGetName; Designer only knows FileGetFileName.
    ("file", 'FileGetFileName("C:\\Temp\\Data")', "Data"),
    ("file", 'FileExists("C:\\Temp\\Data\\NoFile.csv")', False),
    # finance-functions.html (PMT example from the page; the rest are the standard formulas)
    ("finance", "FinancePMT(0.005, 360, -250000, 0, 0)", 1498.88),
    ("finance", "FinanceFV(0.06/12, 10, -200, -500, 1)", 2581.40),
    ("finance", "FinancePV(0.08/12, 12*20, 500, 0, 0)", -59777.15),
    ("finance", "FinanceNPER(0.12/12, -100, -1000, 10000, 1)", 59.6738657),
    ("finance", "FinanceRate(4*12, -200, 8000, 0, 0)", 0.007702),  # Designer, not the exact root
    ("finance", "FinanceNPV(0.1, -10000, 3000, 4200, 6800)", 1188.44),
    ("finance", "FinanceIRR(-70000, 12000, 15000, 18000, 21000, 26000)", 0.086630948),
    ("finance", "FinanceMIRR(0.1, 0.12, -120000, 39000, 30000, 21000, 37000, 46000)", 0.126094),
    ("finance", "FinanceXNPV(0.09, -10000, '2008-01-01', 2750, '2008-03-01', 4250, '2008-10-30', 3250, '2009-02-15', 2750, '2009-04-01')",
     2086.65),
    # Excel prints 0.373362535; it stops iterating at ~1e-8, so compare to 8 places.
    ("finance", "FinanceXIRR(-10000, '2008-01-01', 2750, '2008-03-01', 4250, '2008-10-30', 3250, '2009-02-15', 2750, '2009-04-01')",
     0.37336253),
    ("finance", "FinanceFVSchedule(1, 0.09, 0.11, 0.1)", 1.33089),
    ("finance", "FinanceCAGR(100, 200, 5)", 0.148698355),
    ("finance", "FinanceEffectiveRate(0.0525, 4)", 0.053542667),
    ("finance", "FinanceNominalRate(0.053543, 4)", 0.05250032),
    # --- appended after the first Designer run (append only: the truth CSV is positional) ---
    # Designer printed 0.007702 for FinanceRate(4*12, -200, 8000, 0, 0), not the exact
    # 0.0077015 — these pin its rule. Expected values here are the exact roots.
    ("finance", "FinanceRate(10, -100, 800, 0, 0)", 0.04277),
    ("finance", "FinanceRate(60, -500, 25000, 0, 0)", 0.00618),
    ("finance", "FinanceRate(12, -1000, 10000, 0, 1)", 0.03503),
    ("finance", "FinanceRate(5, 0, -1000, 1500, 0)", 0.08447),
    # --- appended after the second run: Alteryx rounds FinanceRate to 6 decimals, and
    # seven solver shapes fit those five points. These three split all seven apart.
    ("finance", "FinanceRate(6, -3428, 10000, 0, 1)", 0.436263),
    ("finance", "FinanceRate(12, -473, 5000, 0, 1)", 0.02394),
    ("finance", "FinanceRate(48, -1158, 25000, 0, 0)", 0.0389),
]


def norm(v):
    if isinstance(v, dt.datetime):
        s = v.strftime("%Y-%m-%d %H:%M:%S")
        if v.microsecond:
            s += f".{v.microsecond:06d}".rstrip("0").ljust(4, "0")
        return s
    if isinstance(v, (dt.date, dt.time)):
        return v.isoformat()
    return v


def same(got, want):
    if want is NULL:
        return got is None
    if isinstance(want, bool) or isinstance(got, bool):
        return got is want or got == want
    if isinstance(want, (int, float)) and isinstance(got, (int, float)):
        # help pages print 4-15 significant digits; compare at the precision shown
        digits = len(repr(float(want)).split(".")[-1].rstrip("0")) if "." in repr(want) else 0
        return math.isclose(got, want, rel_tol=1e-9) or abs(float(got) - float(want)) <= 10 ** -max(digits, 2)
    return norm(got) == want


TRUTH_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "alteryx_truth")
TRUTH_WF = os.path.join(TRUTH_DIR, "functions_truth.yxmd")
TRUTH_CSV = os.path.join(TRUTH_DIR, "functions_truth.csv")


def make_truth_workflow() -> None:
    """Write a .yxmd that evaluates every case IN ALTERYX DESIGNER.

    It runs on AMP (RunWithE2), like every D'Decor production workflow. The
    command-line engine needs a licence Designer seats lack, so a person opens
    this file in Designer and presses Run once; it writes functions_truth.csv next
    to itself (one column per case). main() then checks Velocity against it."""
    from xml.sax.saxutils import quoteattr
    fields = "\n".join(
        f'        <FormulaField expression={quoteattr(expr)} field="c{k}" size="1000" type="V_WString" />'
        for k, (_, expr, _) in enumerate(CASES))
    os.makedirs(TRUTH_DIR, exist_ok=True)
    open(TRUTH_WF, "w", encoding="utf8").write(f"""<?xml version="1.0"?>
<AlteryxDocument yxmdVer="2025.1" RunE2="T">
  <Nodes>
    <Node ToolID="1">
      <GuiSettings Plugin="AlteryxBasePluginsGui.TextInput.TextInput"><Position x="54" y="90" /></GuiSettings>
      <Properties><Configuration><NumRows value="1" /><Fields><Field name="row" /></Fields>
        <Data><r><c>1</c></r></Data></Configuration></Properties>
      <EngineSettings EngineDll="AlteryxBasePluginsEngine.dll" EngineDllEntryPoint="AlteryxTextInput" />
    </Node>
    <Node ToolID="2">
      <GuiSettings Plugin="AlteryxBasePluginsGui.Formula.Formula"><Position x="174" y="90" /></GuiSettings>
      <Properties><Configuration><FormulaFields>
{fields}
      </FormulaFields></Configuration></Properties>
      <EngineSettings EngineDll="AlteryxBasePluginsEngine.dll" EngineDllEntryPoint="AlteryxFormula" />
    </Node>
    <Node ToolID="3">
      <GuiSettings Plugin="AlteryxBasePluginsGui.DbFileOutput.DbFileOutput"><Position x="294" y="90" /></GuiSettings>
      <Properties><Configuration><File FileFormat="0">.\\functions_truth.csv</File>
        <FormatSpecificOptions><Delimeter>,</Delimeter><ForceQuotes>True</ForceQuotes><HeaderRow>True</HeaderRow>
        <CodePage>65001</CodePage><LineEndStyle>CRLF</LineEndStyle></FormatSpecificOptions></Configuration></Properties>
      <EngineSettings EngineDll="AlteryxBasePluginsEngine.dll" EngineDllEntryPoint="AlteryxDbFileOutput" />
    </Node>
  </Nodes>
  <Connections>
    <Connection><Origin ToolID="1" Connection="Output" /><Destination ToolID="2" Connection="Input" /></Connection>
    <Connection><Origin ToolID="2" Connection="Output" /><Destination ToolID="3" Connection="Input" /></Connection>
  </Connections>
  <Properties><Memory default="True" /><RunWithE2 value="True" /><GlobalRecordLimit value="0" /><TempFiles default="True" />
    <Annotation on="True" includeToolName="False" /><ConvErrorLimit value="10" /><ConvErrorLimit_Stop value="False" />
    <CancelOnError value="False" /><DisableBrowse value="False" /><DisableAllOutput value="False" />
    <MetaInfo><NameIsFileName value="True" /><Name>functions_truth</Name>
      <Description>Velocity parity: evaluates every formula-function test case in Alteryx. Run once.</Description>
    </MetaInfo></Properties>
</AlteryxDocument>
""")
    print(f"wrote {TRUTH_WF}\nOpen it in Alteryx Designer and press Run (Ctrl+R) once.")


# Velocity differs from Designer ON PURPOSE here (a shared server, not a desktop):
DELIBERATE = {
    'GetEnvironmentVariable("PATH")': "server environment variables hold secrets; only "
                                      "names listed in VELOCITY_FORMULA_ENV are visible",
}


def same_as_alteryx(got, text: str) -> bool:
    """Alteryx wrote every case into a V_WString field; compare in that text form."""
    if got is None:
        return text == ""
    if isinstance(got, bool):
        return text in (("True", "1", "-1") if got else ("False", "0"))
    try:
        return math.isclose(float(text), float(got), rel_tol=1e-9, abs_tol=1e-9)
    except (TypeError, ValueError):
        return norm(got) == text or str(norm(got)) == text


def check_truth() -> int:
    import csv
    if not os.path.exists(TRUTH_CSV):
        print(f"\n(no {os.path.relpath(TRUTH_CSV)} yet — run `python {os.path.relpath(__file__)} --make-truth`, "
              "then run the workflow once in Alteryx Designer)")
        return 0
    row = next(csv.DictReader(open(TRUTH_CSV, encoding="utf-8-sig")))
    bad, compared = [], 0
    for k, (page, expr, _) in enumerate(CASES):
        if f"c{k}" not in row or expr in DELIBERATE:
            continue
        compared += 1
        got = CON.execute(f"SELECT {vel_to_sql(expr)}").fetchone()[0]
        if not same_as_alteryx(got, row[f"c{k}"]):
            bad.append((page, expr, row[f"c{k}"], got))
    missing = sum(1 for k in range(len(CASES)) if f"c{k}" not in row)
    print(f"\nVelocity vs REAL Alteryx output ({os.path.relpath(TRUTH_CSV)}): "
          f"{compared - len(bad)}/{compared} agree, {len(DELIBERATE)} deliberate difference(s)"
          + (f", {missing} case(s) not yet run in Designer" if missing else ""))
    for page, expr, want, got in bad:
        print(f"  {page}: {expr}\n     alteryx {want!r}\n     velocity {norm(got)!r}")
    return len(bad)


def main() -> int:
    fails, by = [], {}
    for page, expr, want in CASES:
        try:
            got = CON.execute(f"SELECT {vel_to_sql(expr)}").fetchone()[0]
            ok = same(got, want)
        except Exception as e:  # noqa: BLE001
            got, ok = f"ERROR {str(e)[:160]}", False
        p, f = by.get(page, (0, 0))
        by[page] = (p + ok, f + (not ok))
        if not ok:
            fails.append((page, expr, want, got))
    total = sum(p for p, _ in by.values())
    print(f"Formula functions vs Alteryx help examples: {total}/{len(CASES)} pass")
    for page in sorted(by):
        p, f = by[page]
        print(f"  [{'OK  ' if not f else 'FAIL'}] {page:<12} {p:>3} pass {f:>3} fail")
    for page, expr, want, got in fails:
        print(f"\n  {page}: {expr}\n     want {('Null' if want is NULL else repr(want))}\n     got  {norm(got)!r}")
    return len(fails) + check_truth()


if __name__ == "__main__":
    if "--make-truth" in sys.argv:
        make_truth_workflow()
        sys.exit(0)
    sys.exit(1 if main() else 0)
