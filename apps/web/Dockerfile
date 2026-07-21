FROM node:24.4.1-alpine AS build
RUN corepack enable
WORKDIR /workspace
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml .npmrc ./
COPY packages packages
COPY apps/web apps/web
RUN pnpm install --frozen-lockfile --filter @tagent/web... && pnpm --filter @tagent/web build
FROM nginxinc/nginx-unprivileged:1.29.0-alpine
COPY apps/web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /workspace/apps/web/dist /usr/share/nginx/html
USER nginx
EXPOSE 8080
