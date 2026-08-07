# Deep reference — Formula function library + File Format options

## File Format read/write options (Input/Output Data)
- **CSV/Text:** delimiter (incl. `\0` none), code page, First Row Contains Field Names, quote handling (ignore delimiters in quotes / single quotes / auto / none), line-ending style, write BOM, trim whitespace.
- **Excel (.xlsx/.xlsm):** sheet/range create-new/append/overwrite, First Row Contains Data toggle, cell range `Sheet1$A1:A10`, preserve formatting on overwrite, skip field names.
- **XML:** Return Child Values (default on), Return Outer XML, Return Root Element, ignore XML formatting errors.
- **JSON:** code page, parse value as string.
- **Avro:** Deflate compression, null via union types, code page.
- **Flat:** field length, long/short line allowance, line-ending, trim.
- Formats: zip, gz, tgz, dbase, sdf, mdb, xls/xlsx/xlsm, accdb, csv, dbf, flat, json, mid/mif, tab, shp, avro, spss, sas, xml, yxdb, kml, geo, tde, + ODBC/OLEDB/Teradata.

## Formula — Function library (to make VEL a superset)

### String (37)
Contains(s,t,ci=1), CountWords(s), DecomposeUnicodeForMatch(s), EndsWith(s,t,ci=1), FindNth(s,t,instance), FindString(s,t), GetLeft(s,delim), GetPart(s,delim,idx), GetRight(s,delim), GetWord(s,n), Left(s,len), Length(s), LowerCase(s), MD5_ASCII/UNICODE/UTF8(s), PadLeft(s,len,ch), PadRight(s,len,ch), REGEX_CountMatches(s,p,icase), REGEX_Match(s,p,icase), REGEX_Replace(s,p,r,icase), Replace(s,t,r), ReplaceChar(s,y,z), ReplaceFirst(s,t,r), ReverseString(s), Right(s,len), StartsWith(s,t,ci=1), STRCSPN(s,y), StripQuotes(s), STRSPN(s,y), Substring(s,start,len), TitleCase(s), Trim(s,y), TrimLeft(s,y), TrimRight(s,y), UpperCase(s), UuidCreate()

### DateTime (23)
DateTimeAdd(dt,i,u), DateTimeDay(dt), DateTimeDiff(dt1,dt2,u), DateTimeFirstOfMonth(), DateTimeFormat(dt,f,[l],[tz]), DateTimeHour(dt), DateTimeLastOfMonth(), DateTimeMinutes(dt), DateTimeMonth(dt), DateTimeNow([tz]), DateTimeNowPrecise(digits,[tz]), DateTimeParse(s,f,[l],[tz]), DateTimeQuarter(dt,[Q1Start]), DateTimeSeconds(dt), DateTimeStart(), DateTimeToday(), DateTimeToLocal(dt,[tz]), DateTimeToUTC(dt,[tz]), DateTimeTrim(dt,t), DateTimeWeekNum(dt,[start]), DateTimeWorkDays(dt1,dt2,[start]), DateTimeYear(dt), ToDate(x), ToDateTime(x)

### Math (28)
ABS, ACOS, ASIN, ATAN, ATAN2(y,x), Average(...), AverageNonNull(...), CEIL(x,[mult]), COS, COSH, DISTANCE(fLat,fLon,tLat,tLon), EXP, FACTORIAL, FLOOR(x,[mult]), LOG, LOG10, Median(...), Mod(n,d), PI(), POW(x,e), RAND(), RandInt(n), Round(x,mult), SIN, SINH, SmartRound(x), SQRT, TAN, TANH

### Conditional
IF c THEN t [ELSEIF c2 THEN t2] ELSE f ENDIF · IIF(bool,x,y) · Switch(Value,Default,Case1,Result1,…)

### Conversion (13)
BinToInt(s), CharFromInt(x), CharToInt(s), ConvertFromCodePage(s,cp), ConvertToCodePage(s,cp), HexToNumber(x), IntToBin(x), IntToHex(x), ToDegrees(x), ToNumber(x,[ignoreErr],[keepNulls],[decSep]), ToRadians(x), ToString(x,[numDec],[thousands],[decSep]), UnicodeNormalize(s,Form)

### Operators
+ - * / · = == != < <= > >= · && AND · || OR · ! NOT · IN () · NOT IN () · /* */ · //

## Our VEL gaps to add (superset target)
- **New string:** CountWords, GetLeft, GetRight, GetWord, GetPart, FindNth, ReplaceFirst, ReplaceChar, StripQuotes, UuidCreate, MD5_*, REGEX_CountMatches.
- **DateTime:** add Alteryx-named aliases (DateTimeAdd/Diff/Year/Month/Day/Now/Today/Parse/Format/Trim/Quarter/WeekNum/FirstOfMonth/LastOfMonth) + ToDate/ToDateTime.
- **Math:** trig (SIN/COS/TAN/ASIN/…), FACTORIAL, CEIL/FLOOR with mult, Median, RandInt, SmartRound, DISTANCE, AverageNonNull.
- **Conditional:** SWITCH.
- **Conversion:** CharFromInt/CharToInt, HexToNumber, IntToHex, ToDegrees/ToRadians.
- **Operators:** `IN (...)` / `NOT IN (...)`, `//` and `/* */` comments.
