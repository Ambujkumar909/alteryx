# DB connectors + In-Database model (fetched from Alteryx docs)

## DCM (Data Connection Manager)
- Central place to create/manage connections + credentials.
- Connection scope: **User** (personal) or **System** (shared, admin).
- DB connection types: SQL Server, Oracle, and generic **connection string** (Other).
- Credentials can live in external vaults; connections reusable across tools.

## Connect In-DB tool (the in-DB entry point)
- Flow: choose **Data Source** → **Connection Type** (User/System/File) → driver → **Table or Query** (with optional **Query Builder**).
- Manage Connections or Open File Connection (saved conn file).

## In-Database processing model
1. **Connect** (Connect In-DB) or stream data into temp tables.
2. **Process**: chain In-DB tools — all pushed to the DB as SQL.
3. **Output**: Write back, or stream out.
4. **Execution**: the complete SQL runs at runtime; nothing returns to the engine until the whole in-DB workflow finishes.
- Bridges: **Data Stream In** (memory → temp table), **Data Stream Out** (in-DB → memory). Dual anchors (In-DB + standard).
- In-DB tools: Browse, Connect, Filter, Formula, Join, Sample, Select, Summarize, Transpose, Union, Write; + predictive (Boosted, Trees, Forest, Regression, Score).

## Supported databases
- **Cloud DW:** Snowflake, BigQuery, Redshift, Azure Synapse, Databricks — Read/Write/In-DB.
- **Traditional:** SQL Server (2012–2022), Oracle, **PostgreSQL (Read/Write/In-DB, Spatial w/ PostGIS)**, MySQL, IBM DB2, Teradata.
- **Big data:** Spark, Hive, Impala. All need 64-bit drivers.

## How this maps to OUR engine (DuckDB)
Our engine is *already* "in-database" — every tool compiles to fused SQL. To connect a real DB we use DuckDB extensions:
- **Postgres:** `INSTALL postgres; LOAD postgres; ATTACH 'host=… dbname=… user=… password=…' AS pg (TYPE postgres, READ_ONLY);` → `SELECT * FROM pg.schema.table` (predicates push down).
- **MySQL:** `mysql` extension (ATTACH … TYPE mysql).
- Cloud DW (Snowflake/BigQuery/Redshift) via their DuckDB/ODBC paths later.
So Database Input = attach + pick table; In-DB tools = our existing SQL compiler pointed at the attached DB. Build:
- `POST /api/connections` (host/port/db/user/password, encrypted) → ATTACH + list schemas/tables.
- "Data sources" tab in Input dialog → pick connection → table.
- Wire Database Input/Output + In-DB Connect to it.
