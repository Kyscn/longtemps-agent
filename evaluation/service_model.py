"""Text-only model calls for fictional evaluation inputs. No shell prompts or session history."""
import json
import os
from http.client import HTTPConnection, HTTPException
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from time import perf_counter
import urllib.error
import urllib.request
from urllib.parse import urlsplit


class ModelUnavailable(RuntimeError):
    pass


LOCAL_MODEL = "qwen3.5:4b-q4_K_M"


def ollama_request(path, data=None):
    connection = HTTPConnection("127.0.0.1", 11434, timeout=180)
    try:
        body = None if data is None else json.dumps(data, ensure_ascii=False).encode("utf-8")
        connection.request("GET" if body is None else "POST", path, body=body,
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        result = json.loads(response.read())
        if response.status != 200 or "error" in result:
            raise ModelUnavailable(f"Local Ollama HTTP {response.status}: {result.get('error', '')}")
        return result
    except (OSError, HTTPException, ValueError) as exc:
        raise ModelUnavailable(f"Local Ollama at 127.0.0.1:11434: {exc}") from exc
    finally:
        connection.close()


def ollama_chat(messages, max_tokens, tools=None, *, response_format=None):
    data = {"model": LOCAL_MODEL, "messages": messages, "stream": False,
            "think": False, "keep_alive": "30m",
            "options": {"temperature": 0, "seed": 17, "num_ctx": 8192,
                        "num_batch": 128, "num_predict": max_tokens}}
    if tools:
        data["tools"] = tools
    if response_format is not None:
        data["format"] = response_format
    return ollama_request("/api/chat", data)


class ConfiguredModel:
    def __init__(self, *, name, url=None, credential_file=None, dsh=None, local_ollama=False):
        self.name = name
        self.url = url
        self.credential_file = credential_file
        self.dsh = dsh
        self.local_ollama = local_ollama

    @classmethod
    def from_environment(cls):
        url = os.environ.get("T09_MODEL_URL")
        if url:
            parts = urlsplit(url)
            local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
            if not ((parts.scheme == "http" and local) or parts.scheme == "https"):
                raise ModelUnavailable("T09_MODEL_URL requires HTTPS or loopback HTTP")
            if parts.username or parts.password or parts.query or parts.fragment:
                raise ModelUnavailable("T09_MODEL_URL must not contain credentials or query parameters")
            if not os.environ.get("T09_MODEL_NAME"):
                raise ModelUnavailable("T09_MODEL_NAME is required with T09_MODEL_URL")
            return cls(name=os.environ["T09_MODEL_NAME"], url=url)
        backend = os.environ.get("T09_MODEL_BACKEND", "local")
        if backend == "local":
            return cls(name=LOCAL_MODEL, local_ollama=True)
        if backend != "dsh":
            raise ModelUnavailable("T09_MODEL_BACKEND must be local or dsh")
        dsh = shutil.which("dsh")
        home = Path(os.environ.get("DSH_HOME", Path.home() / ".dsh"))
        layer = home / "profiles/desktop/cordis.patch.yml"
        credentials = home / ".credentials.yaml"
        if dsh and layer.is_file() and credentials.is_file():
            # Parse only the default route stanza. No account token is opened here.
            content = layer.read_text(encoding="utf-8")
            section = re.search(r"(?ms)^- id: agent-default-model\s*\n(.*?)(?=^- |\Z)", content)
            if section and re.search(r"(?m)^    provider: ['\"]?deepseek-account['\"]?\s*$", section[1]):
                model = re.search(r"(?m)^    model: ['\"]?([\w.-]+)['\"]?\s*$", section[1])
                if model:
                    return cls(name=model[1], credential_file=credentials, dsh=dsh)
        raise ModelUnavailable("No configured DSH account route or T09_MODEL_URL/T09_MODEL_NAME")

    def generate(self, messages, *, purpose, max_tokens=512):
        if not isinstance(messages, list) or not messages or any(
            not isinstance(m, dict) or m.get("role") not in {"system", "user", "assistant"}
            or not isinstance(m.get("content"), str) for m in messages
        ):
            raise ValueError("model adapter accepts only text messages")
        clean = [{k: m[k] for k in ("role", "content")} for m in messages]
        if self.local_ollama:
            start = perf_counter()
            result = ollama_chat(clean, max_tokens)
            text = result.get("message", {}).get("content")
            reason = result.get("done_reason")
            if not isinstance(text, str) or (not text.strip() and reason != "length"):
                raise ModelUnavailable("Local Ollama returned no answer text")
            prompt = result["prompt_eval_count"]
            generated = result["eval_count"]
            return {"model": result["model"], "provider": "ollama", "text": text,
                    "usage": {"prompt_tokens": prompt, "completion_tokens": generated,
                              "total_tokens": prompt + generated},
                    "finish": {"kind": "max-tokens" if reason == "length" else reason},
                    "first_token_ms": None,
                    "elapsed_ms": round((perf_counter()-start)*1000, 2)}
        if self.dsh:
            return self._dsh(clean, max_tokens)
        body = json.dumps({"model": self.name, "messages": clean, "temperature": 0,
                           "max_tokens": max_tokens}, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        key = os.environ.get("T09_MODEL_API_KEY")
        if key:
            headers["Authorization"] = "Bearer " + key
        request = urllib.request.Request(self.url, data=body, headers=headers)
        start = perf_counter()
        try:
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *args):
                    return None
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=90) as result:
                reply = json.load(result)
            text = reply["choices"][0]["message"]["content"]
            if not isinstance(text, str) or not text:
                raise ValueError("empty reply")
            return {"model": reply.get("model", self.name), "text": text, "usage": reply.get("usage"),
                    "elapsed_ms": round((perf_counter()-start)*1000, 2), "first_token_ms": None}
        except urllib.error.HTTPError as exc:
            raise ModelUnavailable(f"model endpoint HTTP {exc.code}") from None
        except (OSError, ValueError, KeyError, IndexError) as exc:
            raise ModelUnavailable("model endpoint " + type(exc).__name__) from None

    def _dsh(self, messages, max_tokens):
        with tempfile.TemporaryDirectory(prefix="t09-dsh-") as folder:
            root = Path(folder)
            inp, out = root/"input.json", root/"output.json"
            inp.write_text(json.dumps({"model": self.name, "provider": "deepseek-account",
                                       "max_tokens": max_tokens, "messages": messages}), encoding="utf-8")
            # JSON is YAML. The shipped profile is isolated; only the official
            # credential provider receives the path to the existing credential store.
            patch = [{"id": k, "disabled": True} for k in
                     ("headless-runner", "headless-startup", "session-log-deepseek",
                      "session-title-llm", "session-telemetry-otel", "plugin-package-inventory-deepseek")]
            patch.extend([{"id":"credentials", "disabled": False,
                           "config":{"path":str(self.credential_file), "watch":False}},
                          {"id":"authorization", "disabled": False},
                          {"id":"deepseek-account", "disabled": False},
                          {"insert":[{"id":"t09-raw-model",
                                      "name":str(Path(__file__).with_name("service_dsh.mjs").resolve().as_posix())}]}])
            layer = root/"eval.yml"
            layer.write_text(json.dumps(patch), encoding="utf-8")
            env = dict(os.environ, DSH_HOME=str(root/"dsh"), T09_INPUT=str(inp), T09_OUTPUT=str(out))
            try:
                result = subprocess.run([self.dsh, "--profile", "headless", "--patch", str(layer)],
                                        cwd=root, env=env, capture_output=True, timeout=105)
            except subprocess.TimeoutExpired:
                raise ModelUnavailable("DSH isolated provider timed out") from None
            if not out.is_file():
                raise ModelUnavailable(f"DSH isolated plugin did not produce a response (exit {result.returncode})")
            data = json.loads(out.read_text(encoding="utf-8"))
            if "error" in data:
                raise ModelUnavailable("DSH provider " + data["error"] + " " + " ".join(data.get("location", [])))
            return data


if __name__ == "__main__":
    model = ConfiguredModel.from_environment()
    try:
        print(json.dumps(model.generate([{"role":"user","content":"虚构纸鸢的颜色是蓝色。只回答颜色。"}],
                                        purpose="fiction_probe", max_tokens=128), ensure_ascii=False))
    except ModelUnavailable as exc:
        raise SystemExit(str(exc))
