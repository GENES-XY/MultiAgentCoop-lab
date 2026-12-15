"""JSON-lines worker so the driver can reuse an existing offline tokenizers environment."""
import json
import sys


def main():
    import tokenizers
    tokenizer = tokenizers.Tokenizer.from_file(sys.argv[1])
    print(json.dumps(tokenizers.__version__), flush=True)
    for line in sys.stdin:
        ids = tokenizer.encode(json.loads(line), add_special_tokens=False).ids
        print(len(ids), flush=True)


if __name__ == "__main__":
    main()
