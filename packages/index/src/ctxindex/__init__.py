"""ctxindex — a file's shape without its contents.

from ctxindex import index_file, index_source

skeleton = index_file("packages/code/src/ctx/code/app.py")
print(skeleton.render())
"""

from .skeleton import Item, Skeleton, estimate_tokens, index_file, index_source, parse_terse

__all__ = ["Item", "Skeleton", "estimate_tokens", "index_file", "index_source", "parse_terse"]
