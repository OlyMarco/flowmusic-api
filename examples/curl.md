"""curl cookbook for every main FlowMusic API route (PowerShell friendly)."""

# ==== system =================================================================
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/ready
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/status
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/metrics
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/tools

# ==== account / models =======================================================
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/account
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/account/credits
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/account/session
curl -X POST -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/account/session/refresh
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/models
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/suggestions

# ==== chat-mode generation ===================================================
curl -X POST http://127.0.0.1:8000/v1/music/generations `
  -H "Content-Type: application/json" -H "X-API-Key: $env:FLOWMUSIC_API_KEY" `
  -d '{\"prompt\":\"nostalgic Mandopop about summer\",\"tags\":[\"Mandopop\",\"Dreamy\",\"92 BPM\"],\"lyrics\":\"[Verse 1]\\nSummer wind...\",\"title\":\"Summer Memories\"}'

# ==== direct-mode generation (exact prompt, N takes) =========================
curl -X POST http://127.0.0.1:8000/v1/music/generations `
  -H "Content-Type: application/json" -H "X-API-Key: $env:FLOWMUSIC_API_KEY" `
  -d '{\"prompt\":\"minimal techno, 126 bpm\",\"mode\":\"direct\",\"count\":2,\"title\":\"Night Drive\"}'

# ==== poll / stream ==========================================================
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/music/tasks/fm_xxxxxxxx
curl -N -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/music/tasks/fm_xxxxxxxx/events
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" "http://127.0.0.1:8000/v1/music/tasks?limit=20&active_only=true"
curl -X POST -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/music/tasks/fm_xxxxxxxx/cancel

# ==== lyrics / conversations =================================================
curl -X POST http://127.0.0.1:8000/v1/music/lyrics `
  -H "Content-Type: application/json" -H "X-API-Key: $env:FLOWMUSIC_API_KEY" `
  -d '{\"prompt\":\"hopeful Mandopop chorus about leaving a small town\"}'
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/music/conversations
curl -X POST http://127.0.0.1:8000/v1/music/conversations/CONV_ID/messages `
  -H "Content-Type: application/json" -H "X-API-Key: $env:FLOWMUSIC_API_KEY" `
  -d '{\"message\":\"make it slower and more intimate\"}'

# ==== clips ==================================================================
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" "http://127.0.0.1:8000/v1/music/clips?limit=20"
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/music/clips/CLIP_ID
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/music/clips/CLIP_ID/transcription
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" -o song.m4a "http://127.0.0.1:8000/v1/music/clips/CLIP_ID/download?format=m4a"
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" -o song.wav "http://127.0.0.1:8000/v1/music/clips/CLIP_ID/download?format=wav"
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" -o cover.jpg "http://127.0.0.1:8000/v1/music/clips/CLIP_ID/download?format=cover"
curl -X POST -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/music/clips/CLIP_ID/stems
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" -o vocals.m4a http://127.0.0.1:8000/v1/music/clips/CLIP_ID/stems/vocals
curl -X POST -H "X-API-Key: $env:FLOWMUSIC_API_KEY" "http://127.0.0.1:8000/v1/music/clips/CLIP_ID/loop?loop_format=both"
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" -o loop.ogg "http://127.0.0.1:8000/v1/music/clips/CLIP_ID/loop/download?format=ogg"
curl -X PATCH http://127.0.0.1:8000/v1/music/clips/CLIP_ID `
  -H "Content-Type: application/json" -H "X-API-Key: $env:FLOWMUSIC_API_KEY" `
  -d '{\"title\":\"New title\",\"privacy\":\"unlisted\",\"is_favorite\":true}'

# ==== uploads / images / tools ===============================================
curl -X POST http://127.0.0.1:8000/v1/music/uploads `
  -H "X-API-Key: $env:FLOWMUSIC_API_KEY" -F "file=@demo.mp3" -F "remove_vocals=false"
curl -X POST http://127.0.0.1:8000/v1/music/uploads/from-url `
  -H "Content-Type: application/json" -H "X-API-Key: $env:FLOWMUSIC_API_KEY" `
  -d '{\"url\":\"https://example.com/demo.mp3\"}'
curl -X POST http://127.0.0.1:8000/v1/images `
  -H "Content-Type: application/json" -H "X-API-Key: $env:FLOWMUSIC_API_KEY" `
  -d '{\"prompt\":\"minimal lofi album cover, warm grain\",\"type\":\"clip\",\"target_id\":\"CLIP_ID\"}'
curl -X POST http://127.0.0.1:8000/v1/music/tools/audio__apply_effect `
  -H "Content-Type: application/json" -H "X-API-Key: $env:FLOWMUSIC_API_KEY" `
  -d '{\"args\":{\"clip_id\":\"CLIP_ID\",\"effect\":\"reverb\"}}'

# ==== media ==================================================================
curl -X POST -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/media/clips/CLIP_ID/video
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/media/clips/CLIP_ID/video-status
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/media/videos/quota

# ==== library / discovery / social / raw =====================================
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/playlists
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" "http://127.0.0.1:8000/v1/discover/clips?filter=featured"
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/settings
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/social/users/USER_ID
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" http://127.0.0.1:8000/v1/raw/endpoints
curl -H "X-API-Key: $env:FLOWMUSIC_API_KEY" "http://127.0.0.1:8000/v1/raw/users/me"
