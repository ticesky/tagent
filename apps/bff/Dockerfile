FROM node:24.4.1-alpine AS build
RUN corepack enable
WORKDIR /workspace
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml .npmrc ./
COPY apps/bff/package.json apps/bff/package.json
COPY packages packages
RUN pnpm install --frozen-lockfile --filter @tagent/bff...
COPY apps/bff apps/bff
RUN pnpm --filter @tagent/bff build

FROM node:24.4.1-alpine
RUN addgroup -S app && adduser -S -G app -u 10001 app && corepack enable
WORKDIR /workspace
COPY --from=build /workspace/node_modules /workspace/node_modules
COPY --from=build /workspace/package.json /workspace/package.json
COPY --from=build /workspace/pnpm-workspace.yaml /workspace/pnpm-workspace.yaml
COPY --from=build /workspace/apps/bff /workspace/apps/bff
USER app
CMD ["node", "apps/bff/dist/src/main.js"]
