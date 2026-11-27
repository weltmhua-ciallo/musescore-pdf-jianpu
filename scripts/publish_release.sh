#!/usr/bin/env bash
# Run in the tested checkout after downloading the build job's single ZIP.
set -euo pipefail

tag=${1:?缺少合辑版本标签}
repo=${GITHUB_REPOSITORY:?缺少目标仓库}
if ! [[ "$tag" =~ ^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; then
    echo "合辑版本号应采用 v1.2.3 格式。" >&2
    exit 1
fi
shopt -s nullglob
archives=(dist/MuseScore4-PDF-*-Jianpu-*-macOS.zip)
if [[ ${#archives[@]} != 1 ]]; then
    echo "本次构建应提供一个双插件安装包。" >&2
    exit 1
fi
archive=${archives[0]}
filename=${archive##*/}
commit=$(git rev-parse 'HEAD^{commit}')
marker="<!-- musescore-pdf-jianpu release: $commit -->"
# Create the ref for a manual run. Never move an existing version tag.
if git show-ref --verify --quiet "refs/tags/$tag"; then
    if [[ $(git rev-parse "refs/tags/$tag^{commit}") != "$commit" ]]; then
        echo "该版本标签已指向其他提交，请使用新版本号。" >&2
        exit 1
    fi
else
    gh api --method POST "repos/$repo/git/refs" -f "ref=refs/tags/$tag" -f "sha=$commit" > /dev/null
fi

if ! details=$(gh release view "$tag" --repo "$repo" --json isDraft,body,assets); then
    gh release create "$tag" --repo "$repo" --draft --verify-tag --generate-notes \
        --title "MuseScore 4 双插件 $tag" --notes "下载安装包：$filename

$marker"
    details=$(gh release view "$tag" --repo "$repo" --json isDraft,body,assets)
fi

draft=$(jq -r '.isDraft' <<< "$details")
if [[ "$draft" == true ]] && ! jq -e --arg marker "$marker" '.body | contains($marker)' <<< "$details" >/dev/null; then
    echo "该标签已有单独创建的草稿，请在 Releases 中核对。" >&2
    exit 1
fi
if jq -e --arg name "$filename" 'any(.assets[]; .name == $name and .state == "uploaded")' <<< "$details" >/dev/null; then
    temp=$(mktemp -d)
    trap 'rm -rf -- "$temp"' EXIT
    gh release download "$tag" --repo "$repo" --pattern "$filename" --dir "$temp"
    if ! cmp -s "$archive" "$temp/$filename"; then
        echo "同名附件与本次构建内容不同，请使用新版本号。" >&2
        exit 1
    fi
elif [[ "$draft" == true ]]; then
    # An interrupted upload may leave a zero-byte starter asset on our draft.
    gh release upload "$tag" "$archive" --repo "$repo" --clobber
else
    echo "该版本已发布，其附件与本次构建不符，请使用新版本号。" >&2
    exit 1
fi
if [[ "$draft" == true ]]; then
    gh release edit "$tag" --repo "$repo" --draft=false
fi
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
    printf '已发布 [%s](%s) · %s\n' "$tag" "https://github.com/$repo/releases/tag/$tag" "$filename" >> "$GITHUB_STEP_SUMMARY"
fi
