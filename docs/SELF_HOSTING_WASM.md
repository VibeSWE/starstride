# Self-hosting Starstride on Kubernetes

Run these commands from the repository root. You need Rust, Trunk, Python 3, Docker, push access to an image registry, and kubectl configured for the destination cluster. The cluster must be able to pull the image and have the Tailscale Kubernetes Operator configured for HTTPS ingress.

## 1. Build and verify the release bundle

```sh
rustup target add wasm32-unknown-unknown
trunk build --release
python3 tools/verify_wasm_bundle.py
```

Serve the whole `dist/` directory at the site root over HTTPS. Keep `web/`, `assets/`, the hashed JavaScript and WebAssembly files together with `index.html`. The generated bindings import `web/touch.js` on all browsers. Serve JavaScript as `application/javascript` or `text/javascript`, CSS as `text/css`, and WebAssembly as `application/wasm`. Revalidate the unversioned files under `web/` when deploying a new build. The bundled Nginx configuration handles these rules.

For smaller phone downloads, run `tools/build_wasm_release.sh` with Binaryen, gzip and Brotli installed. It optimizes the module, updates its filename and integrity hash, and verifies the bundle. The Dockerfile precompresses the site for transfer.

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
