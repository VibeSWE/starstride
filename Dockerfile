FROM alpine:3.21 AS compress

RUN apk add --no-cache brotli gzip
WORKDIR /bundle
COPY dist/ ./
RUN find . -type f \( -name '*.wasm' -o -name '*.js' -o -name '*.mjs' \
        -o -name '*.html' -o -name '*.json' -o -name '*.glb' \
        -o -name '*.css' -o -name '*.svg' -o -name '*.ttf' \) \
    -exec sh -ec 'for file do brotli -f -k -q 11 "$file"; gzip -f -k -9 -n "$file"; done' sh {} +

FROM alpine:3.21
RUN apk add --no-cache nginx nginx-mod-http-brotli \
    && chmod o+x /var/lib/nginx \
    && ln -sf /dev/stderr /var/log/nginx/error.log

COPY deploy/nginx.conf /etc/nginx/nginx.conf
COPY --from=compress /bundle/ /usr/share/nginx/html/

USER 101:101
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1

ENTRYPOINT ["nginx"]
CMD ["-g", "daemon off;"]
