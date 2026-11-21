"""模型配置、JSON 调用与公开错误信息的统一入口。"""

import json
import os
from typing import TypeVar
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from fastapi import HTTPException
from pydantic import BaseModel


def complete_json(base_url: str, api_key: str, model: str, prompt: str, payload: dict, timeout: int = 25) -> dict:
    completion_body = {
        "model": model,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        "stream": False,
    }
    if model in {"deepseek-v4.1-flash", "deepseek-v4.1-flash-1017"}:
        completion_body["enable_thinking"] = False
    completion = Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=json.dumps(completion_body, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(completion, timeout=timeout) as response:
        data = json.loads(response.read(1_000_000))
    content = data["choices"][0]["message"]["content"].strip()
    if content.startswith("```") and content.endswith("```"):
        content = content.split("\n", 1)[1].removesuffix("```").strip()
    return json.loads(content)


def model_settings() -> tuple[str, str, str]:
    base_url = os.environ.get("ZHIHU_LLM_BASE_URL", "").strip()
    api_key = os.environ.get("ZHIHU_LLM_API_KEY", "").strip()
    model = os.environ.get("ZHIHU_LLM_MODEL", "").strip()
    if not all((base_url, api_key, model)):
        raise HTTPException(status_code=503, detail="分析服务尚未配置。已共享的勘误仍可查询。")
    return base_url, api_key, model


def review_settings(settings: tuple[str, str, str]) -> tuple[str, str, str]:
    base_url, api_key, model = settings
    return (os.environ.get("ZHIHU_REVIEW_LLM_BASE_URL", "").strip() or base_url,
            os.environ.get("ZHIHU_REVIEW_LLM_API_KEY", "").strip() or api_key,
            os.environ.get("ZHIHU_REVIEW_LLM_MODEL", "").strip() or model)


ModelResponse = TypeVar("ModelResponse", bound=BaseModel)


class ModelTimeout(HTTPException):
    def __init__(self):
        super().__init__(status_code=502, detail="分析服务暂时不可用或返回了无效结果。")


def model_response(
    schema: type[ModelResponse], settings: tuple[str, str, str], prompt: str, payload: dict, timeout: int = 25,
) -> ModelResponse:
    try:
        return schema.model_validate(complete_json(*settings, prompt, payload, timeout=timeout))
    except HTTPError as error:
        if error.code in (401, 403):
            raise HTTPException(status_code=503, detail="模型鉴权失败，请检查服务端密钥、接口地域与模型权限。") from None
        if error.code == 429:
            raise HTTPException(status_code=503, detail="模型服务额度或请求频率受限，请稍后重试。") from None
        raise HTTPException(status_code=502, detail="模型服务请求未完成，请稍后重试。") from None
    except (OSError, KeyError, IndexError, TypeError, AttributeError, ValueError) as error:
        cause = error.reason if isinstance(error, URLError) else error
        if isinstance(cause, TimeoutError):
            raise ModelTimeout() from None
        raise HTTPException(status_code=502, detail="分析服务暂时不可用或返回了无效结果。") from None
