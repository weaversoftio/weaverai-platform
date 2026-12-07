FROM node:25-alpine

WORKDIR /app

# Accept build arg
ARG VITE_API_URL
ENV VITE_API_URL=$VITE_API_URL

# Copy package files (lockfile pins transitive versions for reproducible builds)
COPY package.json package-lock.json ./

# Install dependencies
RUN npm ci

# Copy application code
COPY . .

# Build static assets for production runtime
RUN npm run build

# Run as the built-in non-root `node` user (uid 1000); it owns /app so vite can
# write its cache (node_modules/.vite). Port 5173 (>1024) binds fine as non-root.
RUN chown -R node:node /app
USER node

# Expose port
EXPOSE 5173

# Run preview server (no file watching in cluster)
CMD ["npm", "run", "preview", "--", "--host", "0.0.0.0", "--port", "5173"]

