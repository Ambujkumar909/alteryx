# Velocity web: build the SPA, serve it from nginx, terminate TLS, proxy /api
# to the engine container. VITE_API_URL is baked at BUILD time; empty means
# same-origin relative URLs — the nginx in this image proxies them to the api
# service, so nothing but 80/443 is ever exposed.

FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG VITE_API_URL=
ENV VITE_API_URL=${VITE_API_URL}
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
# SERVER_NAME / SSL_CERT / SSL_KEY are substituted into the template at start
EXPOSE 80 443
