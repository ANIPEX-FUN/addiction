"""Regenerate the server-side Apex descriptor with the workspace's locked protobufjs."""

import argparse
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = """
const fs = require('node:fs')
const { createRequire } = require('node:module')
const protobuf = createRequire(require.resolve('@grpc/proto-loader'))('protobufjs')
const descriptor = new protobuf.Root().loadSync(process.argv[1],{keepCase:true})
const routes = JSON.parse(fs.readFileSync('src/rpc-routes.json', 'utf8'))
for (const name of Object.values(routes)) {
  const [service,method] = name.split('.')
  if (!descriptor.lookupService('addiction.v1.'+service).methods[method]) throw Error(name)
}
process.stdout.write(JSON.stringify(descriptor.toJSON()))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("apex", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    workspace = args.apex.resolve() / "packages/catalog"
    source = ROOT / "proto/addiction/v1/api.proto"
    output = subprocess.check_output(["node", "-e", SCRIPT, str(source)], cwd=workspace)
    target = workspace / "src/addiction.proto"
    descriptor = target.with_suffix(".json")
    if args.check:
        if (
            source.read_text(encoding="utf-8") != target.read_text(encoding="utf-8")
            or output != descriptor.read_bytes()
        ):
            raise SystemExit("Apex contract out of date")
    else:
        shutil.copyfile(source, target)
        descriptor.write_bytes(output)


if __name__ == "__main__":
    main()
