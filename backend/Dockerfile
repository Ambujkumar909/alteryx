FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 VELOCITY_DATA=/data

# Corporate TLS interception (Zscaler here): drop any extra root CAs into
# backend/certs/ and they are trusted for the rest of the build. apt itself is
# plain HTTP so it works before this; the HTTPS steps below (packages.microsoft.com,
# pip) do not. On a network that does not intercept TLS, certs/ holds only
# .gitkeep and both of these lines are a no-op -- so production is unaffected.
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates
COPY certs/ /usr/local/share/ca-certificates/
RUN update-ca-certificates

# ODBC + Microsoft SQL Server driver (for pyodbc / connectorx mssql)
# + pango/fontconfig for WeasyPrint (HTML->PDF with real SVG chart rendering)
RUN apt-get update && apt-get install -y --no-install-recommends curl gnupg ca-certificates unixodbc unixodbc-dev \
    libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libffi8 fonts-dejavu-core \
    && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg \
    && echo "deb [signed-by=/usr/share/keyrings/microsoft-prod.gpg] https://packages.microsoft.com/debian/12/prod bookworm main" > /etc/apt/sources.list.d/mssql-release.list \
    && apt-get update \
    && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 \
    && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /data
COPY requirements.txt .
# pip trusts certifi's bundle, not the system store, so aim it at the system
# bundle refreshed above. Inline (not ENV) to keep it a build-only concern.
RUN PIP_CERT=/etc/ssl/certs/ca-certificates.crt pip install --no-cache-dir -r requirements.txt

# Barlow (SIL Open Font License) is the D'Decor report face. WeasyPrint resolves
# fonts through fontconfig, so the family has to exist in the image for a rendered
# PDF to match the Designer output rather than falling back to DejaVu.
COPY app/fonts /usr/local/share/fonts/barlow
RUN fc-cache -f >/dev/null 2>&1 || true

COPY app ./app

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
