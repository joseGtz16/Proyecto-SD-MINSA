# realtime-gateway (Node.js 20): WebSocket + AMQP + RxJS
#   docker build -t minsa-realtime:2.0 services/realtime-gateway
FROM node:25-alpine

ENV NODE_ENV=production
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm install --omit=dev --no-audit --no-fund
COPY server.js streams.js ./
COPY public/ public/

USER node
EXPOSE 8090
CMD ["node", "server.js"]
