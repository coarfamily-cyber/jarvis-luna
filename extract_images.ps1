# Stuffed Dog Digital ZIP에서 이미지 추출
# H-7: 저장소 경로는 스크립트 자신의 위치($PSScriptRoot)로 구한다. 하드코딩 절대경로 금지.
$zipPath = Join-Path $PSScriptRoot "stuffed-dog-digital-clone.zip"
$extractPath = Join-Path $PSScriptRoot "stuffed-dog-digital-clone"
$imagesPath = Join-Path $PSScriptRoot "images"

# ZIP 파일 압축 해제
if (Test-Path $zipPath) {
    Expand-Archive -Path $zipPath -DestinationPath $extractPath -Force
    Write-Host "✅ ZIP 추출 완료: $extractPath"

    # 이미지 파일 찾기
    $imageFiles = Get-ChildItem -Path $extractPath -Recurse -Include *.png, *.jpg, *.jpeg, *.gif, *.webp
    Write-Host "📁 찾은 이미지: $($imageFiles.Count)개"

    # 이미지 목록 출력
    $imageFiles | ForEach-Object {
        Write-Host "  - $($_.FullName)"
    }
} else {
    Write-Host "❌ ZIP 파일을 찾을 수 없습니다: $zipPath"
}
