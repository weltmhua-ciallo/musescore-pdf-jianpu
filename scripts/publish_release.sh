#!/usr/bin/env bash
# Run in the tested checkout after downloading both validated platform ZIPs.
set -euo pipefail

tag=${1:?缺少合辑版本标签}
repo=${GITHUB_REPOSITORY:?缺少目标仓库}
if ! [[ "$tag" =~ ^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; then
    echo "合辑版本号应采用 v1.2.3 格式。" >&2
    exit 1
fi
shopt -s nullglob
mac=(dist/MuseScore4-PDF-*-Jianpu-*-macOS.zip)
win=(dist/MuseScore4-PDF-*-Jianpu-*-Windows.zip)
if [[ ${#mac[@]} != 1 || ${#win[@]} != 1 ]]; then
    echo "发布需要本次版本的 macOS 和 Windows 安装包各一份。" >&2
    exit 1
fi
if [[ "${mac[0]%-macOS.zip}" != "${win[0]%-Windows.zip}" ]]; then
    echo "两个安装包的插件版本不一致。" >&2
    exit 1
fi
archives=("${mac[0]}" "${win[0]}")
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
        --title "MuseScore 4 双插件 $tag" --notes "macOS：${mac[0]##*/}
Windows：${win[0]##*/}

$marker"
    details=$(gh release view "$tag" --repo "$repo" --json isDraft,body,assets)
fi

draft=$(jq -r '.isDraft' <<< "$details")
if [[ "$draft" == true ]] && ! jq -e --arg marker "$marker" '.body | contains($marker)' <<< "$details" >/dev/null; then
    echo "该标签已有单独创建的草稿，请在 Releases 中核对。" >&2
    exit 1
fi
temp=$(mktemp -d)
trap 'rm -rf -- "$temp"' EXIT
for archive in "${archives[@]}"; do
    filename=${archive##*/}
    if jq -e --arg name "$filename" 'any(.assets[]; .name == $name and .state == "uploaded")' <<< "$details" >/dev/null; then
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
done
if [[ "$draft" == true ]]; then
    gh release edit "$tag" --repo "$repo" --draft=false
fi
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
    printf '已发布 [%s](%s) · %s\n' "$tag" "https://github.com/$repo/releases/tag/$tag" "macOS / Windows" >> "$GITHUB_STEP_SUMMARY"
fi
