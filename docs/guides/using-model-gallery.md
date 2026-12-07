# Model Gallery — User Guide

Upload a model → verify it → deploy it → start serving.

**In one sentence:** Model Gallery is where you upload and keep model files. **Models** is where you see models that are currently running.

> **For platform operators / engineers:** technical detail (Jobs, APIs, env vars) lives in [Model Gallery reference](../frontend/pages/model-gallery.md).

---

## How it works

![Model Gallery flow: Setup → Upload → Gallery → Deploy → Serve](assets/model-gallery-flow.png)

| Step | What you do |
|---|---|
| **1. Prepare** | Create a supported archive containing a Hugging Face model. |
| **2. Upload** | Go to **Serving → Model Gallery**, select a GPU node, and upload the archive. |
| **3. Verify** | The platform extracts the archive and checks the model files. |
| **4. Deploy** | Choose the recommended profile and a GPU, then deploy. |
| **5. Serve** | The running model appears under **Serving → Models**. Logs and monitoring are available there. |

---

## Before you start

Your platform administrator should make sure the environment is ready:

1. **Model Gallery storage** is configured under **Management → Platform**.
2. The **`/srv/weaver/models`** folder exists on the GPU node.
3. The **import** and **vLLM** images are available on the node.
4. The **GPU Operator** is installed.

If **Upload model** redirects you to Management → Platform: Model Gallery storage is not configured yet. Contact your platform administrator.

---

## 1. Prepare the model archive

**Recommended format:** Use a `.tar.gz` archive containing a standard Hugging Face Transformers model.

### What must be inside the archive?

For a normal upload, think of the archive as having two required parts:

| File / item | Required? | What it is |
|---|---|---|
| **`config.json`** | **Yes** | Describes the model architecture. It must contain `model_type` or `architectures`. |
| **Model weights** | **Yes** | Use `.safetensors` when possible. A single file or multiple shards are supported. |
| **Tokenizer files** | Recommended | Files such as `tokenizer.json`, `tokenizer_config.json`, or `tokenizer.model`. Missing tokenizer files may produce a warning. |

### Simple example

A good archive can look like this:

```text
config.json
model.safetensors
tokenizer.json
tokenizer_config.json
```

If the model is split into multiple weight files, include the index file and **every** shard it references:

```text
config.json
model.safetensors.index.json
model-00001-of-00002.safetensors
model-00002-of-00002.safetensors
tokenizer.json
```

**Supported archive types:** `.tar.gz` / `.tgz` (recommended), `.tar`, or `.zip`.

**Model name:** lowercase letters, numbers, and hyphens only, up to 63 characters. Example: `bge-m3`.

Pack from the model folder:

```bash
tar czf bge-m3.tar.gz -C /path/to/bge-m3 .
```

### What not to upload

| Do not upload | What to do instead |
|---|---|
| **GGUF** (`.gguf`) | Use a llama.cpp deployment, or convert the model to Hugging Face safetensors. |
| **CTranslate2 / faster-whisper** model packages | Use the Whisper deployment flow instead of Model Gallery. |
| **Archive without `config.json`** | Export/download a standard Hugging Face checkpoint first. |
| **Incomplete sharded model** | Include every shard listed in `model.safetensors.index.json`. |
| **Scripts or executable binaries** | Remove `.sh`, `.exe`, `.so`, `.dll`, and other executables from the archive. |

**Disk space:** During extraction, the GPU node should have roughly **twice the archive size** available.

---

## 2. Upload the model

1. Open **Serving → Model Gallery**.
2. Select the **GPU node** where the model should be stored.
3. Click **Upload model**.
4. Enter the **model name** and select the archive.
5. Start the upload.

### What happens after you click Upload?

| Status | Meaning |
|---|---|
| **Uploading** | The browser sends the archive to temporary storage. |
| **Extracting** | The GPU node unpacks the archive. |
| **Verifying** | The platform checks the model structure and files. |
| **Finalizing** | The verified files are moved into the Model Gallery folder. |

You can leave the page. Upload/import progress is also visible under **Serving → Models → Gallery imports**.

### Upload result

- **Verified** — Ready to deploy.
- **Verified with warnings** — The model is usable, but something optional is missing (for example tokenizer files).
- **Rejected / Invalid** — The archive must be corrected and uploaded again.

**Important:** A successful upload does **not** start the model. It only adds the model files to the Gallery.

---

## 3. Review the Model Gallery

After a successful upload, the model appears as a row in **Serving → Model Gallery**.

| Feature | What it tells you |
|---|---|
| **Verification status** | Whether the model passed validation. |
| **Model information** | Type, size, and context information. |
| **VRAM fit** | An estimate of whether the model fits on the available GPU memory. |
| **Deploy** | Opens the deployment form. |
| **Remove** | Deletes the model files from the node. This is blocked while a running deployment still uses them. |

**Gallery vs Models:** Removing a Gallery entry deletes the stored model files. Deleting a running deployment under **Models** does **not** delete the Gallery files.

---

## 4. Deploy the model

1. Click **Deploy** on a verified model.
2. Enter a **deployment name**.
3. Choose the **recommended profile**.
4. Optionally choose a **specific GPU**.
5. Review the summary and click **Deploy**.

### Which profile should I choose?

**Simple rule:** Use the profile recommended by the page. Only choose a **Context** profile when you specifically need longer prompts/conversations.

| Profile | Best for |
|---|---|
| **Embedding / reranker** | Small embedding or reranking models |
| **Size · Small** | Models below about 8 GiB |
| **Size · Medium** | Models around 8–20 GiB |
| **Size · Large** | Models around 20 GiB and above |
| **Context profiles** | Only when longer prompts are required |

If a profile is disabled, the page shows the reason — usually not enough free GPU memory, or the model does not support that context length.

### GPU choice

- **Let the platform choose** — recommended for most deployments.
- **Choose a specific GPU** — use this when you intentionally want to pin the deployment to one physical GPU.

### Optional deployment options

| Option | What it does |
|---|---|
| **Add to LiteLLM / gateway** | Registers the model in the gateway when LiteLLM is installed. |
| **External access** | Creates an external route/hostname when the required gateway feature is available. |
| **Advanced** | Manual resource and vLLM settings. Use only when required. |

---

## 5. Manage the running model

After deployment succeeds, the model moves from “stored files” to an active serving deployment.

| What you need | Where to find it |
|---|---|
| Running models | **Serving → Models** |
| Upload/import progress | **Serving → Models → Gallery imports** |
| Logs | Models → **View Logs** |
| Performance and GPU monitoring | **Serving → Monitoring** |

---

## Quick FAQ

**Where should I upload models?**  
Use **Serving → Model Gallery → Upload model**.

**Why is upload blocked?**  
Usually Model Gallery storage is not configured, or the selected GPU node does not have enough free disk space.

**Why can't I remove a model from the Gallery?**  
A running deployment is still using the files. Delete the serving deployment first.

**Why does deployment say the vLLM image is missing?**  
The serving image must already be available on the GPU node. Contact your platform administrator.

**Can I upload again with the same model name?**  
Use a new name, or remove the old Gallery entry first when it is no longer in use.

---

## Final checklist

- [ ] Storage is configured by the platform administrator.
- [ ] The selected GPU node has enough free disk space.
- [ ] The archive contains `config.json` and model weights.
- [ ] The upload result is **Verified** or **Verified with** acceptable warnings.
- [ ] The recommended deployment profile is selected.
- [ ] Deployment completed and the model is visible under **Serving → Models**.
