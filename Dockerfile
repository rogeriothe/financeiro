FROM oven/bun:1-slim AS deps

WORKDIR /app
COPY package.json bun.lock ./
RUN bun install --frozen-lockfile

FROM node:22-slim AS runtime

WORKDIR /app
ENV NODE_ENV=production \
    PORT=3000

COPY --from=deps --chown=node:node /app/node_modules ./node_modules
COPY --chown=node:node package.json tsconfig.json server.ts ./
COPY --chown=node:node app ./app
COPY --chown=node:node views ./views
COPY --chown=node:node public ./public
COPY --chown=node:node src/assets ./src/assets

USER node

EXPOSE 3000

CMD ["npm", "start"]
