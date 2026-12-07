export interface VllmModelConfigFlag {
  name: string
  description?: string
  defaultValue?: string
  choices?: string[]
  aliases?: string[]
}

const vllmModelConfigFlags: VllmModelConfigFlag[] = [
  {
    name: '--model',
    description: 'Name or path of the Hugging Face model to use.',
    defaultValue: 'Qwen/Qwen3-0.6B',
  },
  {
    name: '--runner',
    description: 'Type of model runner to use.',
    defaultValue: 'auto',
    choices: ['auto', 'draft', 'generate', 'pooling'],
  },
  {
    name: '--convert',
    description:
      'Convert model using adapter modes for classify/embed use cases.',
    defaultValue: 'auto',
    choices: ['auto', 'classify', 'embed', 'none'],
  },
  {
    name: '--tokenizer',
    description: 'Name or path of tokenizer. If unset, model path is used.',
  },
  {
    name: '--tokenizer-mode',
    description: 'Tokenizer backend/mode selection.',
    defaultValue: 'auto',
    choices: ['auto', 'deepseek_v32', 'hf', 'mistral', 'slow'],
  },
  {
    name: '--trust-remote-code',
    aliases: ['--no-trust-remote-code'],
    description: 'Trust remote model/tokenizer code from Hugging Face.',
    defaultValue: 'False',
  },
  {
    name: '--dtype',
    description: 'Data type for model weights and activations.',
    defaultValue: 'auto',
    choices: ['auto', 'bfloat16', 'float', 'float16', 'float32', 'half'],
  },
  {
    name: '--seed',
    description: 'Random seed for reproducibility across workers.',
    defaultValue: '0',
  },
  {
    name: '--hf-config-path',
    description: 'Optional Hugging Face config path to load.',
  },
  {
    name: '--allowed-local-media-path',
    description:
      'Allow local media file access from listed server directories.',
    defaultValue: '""',
  },
  {
    name: '--allowed-media-domains',
    description: 'Restrict multi-modal media URLs to these domains.',
  },
  {
    name: '--revision',
    description: 'Model revision: branch, tag, or commit.',
  },
  {
    name: '--code-revision',
    description: 'Revision for model code on Hugging Face Hub.',
  },
  {
    name: '--tokenizer-revision',
    description: 'Revision for tokenizer on Hugging Face Hub.',
  },
  {
    name: '--max-model-len',
    description:
      'Maximum context length (prompt + output). Supports k/m/g and auto.',
  },
  {
    name: '--quantization',
    aliases: ['-q'],
    description: 'Quantization method for model weights.',
  },
  {
    name: '--allow-deprecated-quantization',
    aliases: ['--no-allow-deprecated-quantization'],
    description: 'Allow deprecated quantization methods.',
    defaultValue: 'False',
  },
  {
    name: '--enforce-eager',
    aliases: ['--no-enforce-eager'],
    description: 'Force eager mode and disable CUDA graph hybrid execution.',
    defaultValue: 'False',
  },
  {
    name: '--enable-return-routed-experts',
    aliases: ['--no-enable-return-routed-experts'],
    description: 'Return routed experts in responses when supported.',
    defaultValue: 'False',
  },
  {
    name: '--max-logprobs',
    description: 'Maximum logprobs count returned by sampling APIs.',
    defaultValue: '20',
  },
  {
    name: '--logprobs-mode',
    description: 'Select raw/processed logits or logprobs output behavior.',
    defaultValue: 'raw_logprobs',
    choices: [
      'processed_logits',
      'processed_logprobs',
      'raw_logits',
      'raw_logprobs',
    ],
  },
  {
    name: '--disable-sliding-window',
    aliases: ['--no-disable-sliding-window'],
    description: 'Disable model sliding-window behavior where supported.',
    defaultValue: 'False',
  },
  {
    name: '--disable-cascade-attn',
    aliases: ['--no-disable-cascade-attn'],
    description: 'Disable cascade attention (enabled only when beneficial).',
    defaultValue: 'True',
  },
  {
    name: '--skip-tokenizer-init',
    aliases: ['--no-skip-tokenizer-init'],
    description:
      'Skip tokenizer/detokenizer initialization; use token IDs directly.',
    defaultValue: 'False',
  },
  {
    name: '--enable-prompt-embeds',
    aliases: ['--no-enable-prompt-embeds'],
    description: 'Allow prompt embeddings input via prompt_embeds.',
    defaultValue: 'False',
  },
  {
    name: '--served-model-name',
    description: 'API model name(s) exposed by server responses and metrics.',
  },
  {
    name: '--config-format',
    description: 'Model config format selection.',
    defaultValue: 'auto',
    choices: ['auto', 'hf', 'mistral'],
  },
  {
    name: '--hf-token',
    description: 'HF bearer token or use local token from hf auth login.',
  },
  {
    name: '--hf-overrides',
    description: 'JSON overrides merged into Hugging Face config.',
    defaultValue: '{}',
  },
  {
    name: '--pooler-config',
    description: 'JSON pooler settings for pooling models.',
  },
  {
    name: '--generation-config',
    description: 'Generation config source: auto, vllm, or custom folder path.',
    defaultValue: 'auto',
  },
  {
    name: '--override-generation-config',
    description: 'JSON generation config overrides merged at runtime.',
    defaultValue: '{}',
  },
  {
    name: '--enable-sleep-mode',
    aliases: ['--no-enable-sleep-mode'],
    description: 'Enable engine sleep mode on supported CUDA/HIP platforms.',
    defaultValue: 'False',
  },
  {
    name: '--model-impl',
    description: 'Select model implementation backend.',
    defaultValue: 'auto',
    choices: ['auto', 'terratorch', 'transformers', 'vllm'],
  },
  {
    name: '--override-attention-dtype',
    description: 'Override attention dtype when needed.',
  },
  {
    name: '--logits-processors',
    description: 'Comma-separated logits processor class names/definitions.',
  },
  {
    name: '--io-processor-plugin',
    description: 'IO processor plugin name loaded at startup.',
  },
  {
    name: '--renderer-num-workers',
    description: 'Renderer thread pool size for tokenization/template/MM prep.',
    defaultValue: '1',
  },
]

export default vllmModelConfigFlags
