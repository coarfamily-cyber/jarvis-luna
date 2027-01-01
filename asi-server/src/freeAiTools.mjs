/**
 * List of free open-source / free-tier AI tools recommended for GitHub projects.
 */
export function getFreeAiTools() {
  return [
    {
      name: 'Hugging Face Transformers',
      description: 'State-of-the-art models and pipelines, free for open-source use.',
      repoUrl: 'https://github.com/huggingface/transformers',
    },
    {
      name: 'LangChain',
      description: 'Framework for building LLM-driven applications.',
      repoUrl: 'https://github.com/langchain-ai/langchain',
    },
    {
      name: 'llama.cpp',
      description: 'Run LLaMA and open-weight models locally on CPU or GPU.',
      repoUrl: 'https://github.com/ggml-org/llama.cpp',
    },
    {
      name: 'OpenAI Node SDK',
      description: 'Official TypeScript/Node SDK compatible with OpenAI and OpenAI-compatible endpoints.',
      repoUrl: 'https://github.com/openai/openai-node',
    },
    {
      name: 'Google Gen AI JS SDK (Gemini free tier)',
      description: 'Official Google Gemini JavaScript/TypeScript SDK with free tier support.',
      repoUrl: 'https://github.com/googleapis/js-genai',
    },
    {
      name: 'DeepSpeed',
      description: 'Optimization library for large model training and inference, open-source.',
      repoUrl: 'https://github.com/deepspeedai/DeepSpeed',
    },
    {
      name: 'FastAPI',
      description: 'Python web framework widely used for AI APIs, free and open-source.',
      repoUrl: 'https://github.com/fastapi/fastapi',
    },
    {
      name: 'MLflow',
      description: 'Open-source platform for managing the ML and LLM lifecycle.',
      repoUrl: 'https://github.com/mlflow/mlflow',
    },
    {
      name: 'Haystack',
      description: 'Open-source framework for building search and RAG pipelines.',
      repoUrl: 'https://github.com/deepset-ai/haystack',
    },
    {
      name: 'AutoGPT',
      description: 'Open-source autonomous AI agent framework, community driven.',
      repoUrl: 'https://github.com/Significant-Gravitas/AutoGPT',
    },
  ];
}