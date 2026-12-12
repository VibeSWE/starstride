# Self-hosting Starstride on Kubernetes

Run these commands from the repository root. You need Rust, Trunk, Python 3, Docker, push access to an image registry, and kubectl configured for the destination cluster. The cluster must be able to pull the image and have the Tailscale Kubernetes Operator configured for HTTPS ingress.

## 1. Build and verify the release bundle

Install Binaryen (`wasm-opt`), gzip and Brotli. The release script runs Trunk for both interfaces, verifies the files, and reports compressed engine sizes.

```sh
rustup target add wasm32-unknown-unknown
tools/build_wasm_release.sh
```

Deploy the entire `dist/` directory at the site root. Both engine pairs must be present. The page checks the input device and the optional `?touch=1` or `?touch=0` override before fetching one pair. The loader starts the course preview requests while the engine downloads. If you need a single universal module for development, use `trunk build --release`.

The bundled Dockerfile precompresses the files. Nginx serves matching Brotli or gzip responses, uses `application/wasm` for WASM and caches fingerprinted files for one year. Keep `index.html` and the unversioned `web/` modules revalidating so a return visit picks up changes. Use HTTPS for browser Brotli support.

Before publishing, check the [phone playtest](PLAYTEST_GUIDE.md#phone-playtest) and confirm the verifier passes.

## 2. Build and push the image

Replace `<your-registry>` with the registry path where you publish images.

```sh
IMAGE='<your-registry>/starstride:latest'
docker build -t "$IMAGE" .
docker push "$IMAGE"
```

## 3. Deploy the image

Use the same shell so that `IMAGE` refers to the image you pushed. This command substitutes the image reference as it applies the template.

```sh
sed "s|<your-registry>/starstride:latest|$IMAGE|g" deploy/k8s/starstride-template.yaml | kubectl apply -f -
kubectl -n starstride rollout status deployment/starstride
kubectl -n starstride get ingress starstride
```

The Service forwards port 80 to the container on port 8080. Kubernetes checks `/healthz` for readiness and liveness.

## 4. Verify the live headers

Wait for the operator to populate the Ingress address. From a device with access to the tailnet, replace `<url>` with the HTTPS origin for that address and run the live check.

```sh
python3 tools/cluster_health_check.py --url '<url>'
```
