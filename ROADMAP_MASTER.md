# ROADMAP MASTER — News Voice Bot

## Rà soát 2026-09-18 (v0.9.22 — Fix nhạc nền im sau digest)
- [x] Phân tích log: sau "Hết bài" + digest post → im đến tin mới
- [x] Fix `_on_stream_end_locked` (hết tin + queue trống → force music)
- [ ] Deploy Railway + verify: sau tin cuối lô 20 / sau digest → nhạc chạy liên tục
- [ ] Nếu vẫn im: soi thêm early-return (playback/idle) hoặc race với digest convert

## Rà soát 2026-09-17 (v0.9.21 — Chống Live TTS đọc lặp câu)
- [x] Phân tích: bug sau thêm gemini-3.8-live; log không có cùng guid play 2 lần
- [x] Fix system instruction Live: CRITICAL đọc mỗi câu đúng 1 lần
- [ ] Deploy Railway + nghe thử tin dài / tin nhiều câu — xác nhận hết lặp
- [ ] Nếu vẫn lặp: cân nhắc fallback REST-first tạm hoặc tăng chunk boundary

## Rà soát 2026-09-16 (v0.9.2 — Fix ImportError deploy crash)

- [x] ImportError next_model_in_chain từ gemini_pool (tts.py v0.9.2 gọi nhưng pool chưa có)
- [x] pick_slot / wait_and_pick thiếu locked_model param
- [ ] Deploy Railway xác nhận process start OK
- [ ] Nghe thử TTS sau khi pool start được

## Rà soát 2026-09-16 (v0.9.1 — sweep không chạm nổi model kế khi outage diện rộng + bỏ hẳn gTTS)

- [x] Log Railway thật sau [0.9.0] xác nhận đúng nghi ngờ của bro: 9-10
      lần thử liên tiếp 100% cùng 1 model (REST-1), chưa từng chạm
      REST-2/Live trước khi rớt gTTS. Nguyên nhân: 76 key × 8s timeout
      cần ~608s để vét cạn 1 model, vượt xa `GEMINI_POOL_BUDGET=65s`. Đã
      thêm `MAX_CONSECUTIVE_FAIL_PER_MODEL=20` để sweep rớt model sớm
      hơn khi có tín hiệu outage rõ ràng. Xem CHANGELOG [0.9.1].
- [x] Đổi thứ tự 2 model Live: `gemini-3.1-flash-live-preview` trước
      `gemini-2.5-flash-native-audio-preview-12-2025` (theo yêu cầu bro).
- [x] Bỏ hẳn fallback gTTS — không còn "còn hơn im lặng", giờ nếu cả 4
      model Gemini đều fail thì bỏ qua tin đó luôn (raise `TTSError`,
      caller đã xử lý sẵn).
- [ ] 🔴 QUAN TRỌNG — Deploy [0.9.1], nghe thử lúc 1 model REST đang die
      diện rộng thật (không giả lập), xem log
      `[GeminiPool] model=... fail 20 lần liên tiếp → block TOÀN BỘ
      model` có xuất hiện và sweep có chạm tới model kế (REST-2 hoặc
      Live) trong cùng 1 lần đọc tin hay không.
- [ ] 🔴 Xác nhận trải nghiệm khi CẢ 4 model đều fail thật (outage cực
      đoan, hiếm) — tin đó sẽ bị bỏ qua hoàn toàn (im lặng), không còn
      gTTS chống lưng. Bro cần xác nhận đây là hành vi chấp nhận được
      (đánh đổi với việc không muốn nghe giọng gTTS nữa).
- [ ] Cân nhắc N=20 có phải số tối ưu không sau khi nghe thử thực tế —
      hiện là ước lượng theo yêu cầu bro ("N=3 bỏ cuộc sớm quá"), có thể
      cần chỉnh lại dựa trên log thật (VD nếu 20 lần fail vẫn mất quá
      nhiều thời gian trước khi chuyển model, hoặc ngược lại 20 vẫn chưa
      đủ tín hiệu để kết luận model die).
- [ ] (Không bắt buộc, ngoài scope [0.9.1]) Comment cũ trong
      `core/news_engine.py`/`core/news_digest.py` vẫn nhắc gTTS như lý do
      outer timeout 110s — không ảnh hưởng hành vi chạy, chỉ là docs hơi
      lỗi thời. Dọn khi nào bro tiện, không gấp.

---

## Rà soát 2026-09-16 (v0.9.0 — fix round-robin sai thứ tự Live-trước-REST + fallback gTTS bị huỷ ngang)

- [x] Đúng như dự đoán ở mục cuối phần [0.8.1] bên dưới ("nếu thấy pool
      nghiêng hẳn về live... không phải bug") — HOÁ RA LÀ BUG THẬT: bro
      report đúng hiện tượng "chime kêu nhưng không đọc, quay lại nhạc"
      lặp liên tục. Đối chiếu VDDubb gốc xác nhận: `TTS_WEIGHTS` cũ khiến
      Live LUÔN được vét cạn trước REST — sai hoàn toàn yêu cầu thật của
      ReadAloud (REST trước, Live fallback). Đã sửa dứt điểm — bỏ hẳn
      weighted cycle, thay `TTS_PRIORITY` thứ tự cứng. Xem CHANGELOG
      [0.9.0].
- [ ] 🔴 QUAN TRỌNG — Deploy [0.9.0], nghe thử vài tin/digest với đủ 76
      key thật, xem log `[TTS/Pool] model=... key=...` xác nhận LUÔN bắt
      đầu bằng `gemini-2.5-flash-preview-tts`/`gemini-3.1-flash-tts-preview`
      (REST) trước khi thấy nhắc tới 2 model Live
      (`*-native-audio-preview*`/`*-live-preview*`).
- [ ] 🔴 Xác nhận bản tin được đọc bình thường ngay cả khi vài key REST
      đầu tiên dính 429 — phải tự chuyển sang key REST khác (không nhảy
      thẳng qua Live) cho tới khi hết cả 76 key REST của model 1 rồi
      model 2 mới rơi xuống Live.
- [ ] 🔴 QUAN TRỌNG — Test tình huống pool bị treo diện rộng (VD tạm thời
      chặn domain `generativelanguage.googleapis.com` hoặc cố tình dùng
      key sai để ép fail hàng loạt) — xác nhận bản tin VẪN được đọc bằng
      gTTS (giọng khác Kore) thay vì bị bỏ hoàn toàn như log cũ.
- [ ] Đo thử độ trễ thực tế khi có vài chục key REST đầu bị block cùng
      lúc (429 dồn dập giờ cao điểm) — với `GEMINI_POOL_BUDGET=65s` +
      `SLOT_TIMEOUT=8s`, ước tính quét được ~8 slot treo thật (worst-case)
      hoặc hàng chục slot fail nhanh trước khi rơi gTTS; xác nhận con số
      này chấp nhận được cho trải nghiệm nghe thật.

## Rà soát 2026-09-16 (v0.8.1 — fix TTS timeout kẹt cứng 1 slot)

- [x] 🔴 QUAN TRỌNG — Deploy v0.8.0, nghe thử vài tin/digest, xem log
      `[TTS/Pool] model=... key=...` xác nhận CÓ xoay qua nhiều model
      khác nhau. → Đã làm, PHÁT HIỆN BUG: log không hề có dòng
      `[TTS/Pool] ... fail` nào trước khi "TTS timeout (60s)" nổ ra —
      pool kẹt cứng ở 1 slot suốt 60s, chưa từng cycle. Đã fix ở [0.8.1]
      (`SLOT_TIMEOUT=20s` + outer timeout 60s→90s). Cần bro deploy lại
      bản [0.8.1] rồi lặp lại đúng việc kiểm tra này lần nữa.
- [ ] 🔴 QUAN TRỌNG (lặp lại sau khi deploy [0.8.1]) — Xác nhận log giờ
      xuất hiện `[TTS/Pool] model=... key=... slot timeout (20s) →
      chuyển slot khác.` trong vòng ~20s mỗi khi 1 slot chết, thay vì im
      lặng 60-90s như log cũ.
- [ ] Nghe thử tình huống thực tế: nhạc nền phát xong ngay sau khi 1-2
      slot đầu treo — xác nhận bản tin vẫn được đọc (trễ thêm ~20-40s)
      thay vì bị bỏ hẳn như log cũ (`Lỗi speak tin, bỏ qua sang tin
      khác`).
- [ ] 🔴 Test tình huống rate-limit thật (429) — xác nhận model/key đó bị
      block đúng thời gian (parse "retry in Xs" từ Google, hoặc fallback
      60s mặc định), và các model/key khác vẫn dùng bình thường trong
      lúc đó (không bị block lây).
- [ ] 🔴 QUAN TRỌNG — Test nhánh gTTS thật (network call tới
      `translate.google.com`, KHÔNG test được trong sandbox vì ngoài
      domain whitelist) — cố tình để sai hết key hoặc set env key rỗng
      tạm thời để ép pool cạn slot, nghe thử audio gTTS ra có nghe được
      không, ffmpeg decode MP3→PCM có lỗi gì không, độ trễ tổng thể
      (pool 5s chờ + thử hết ~8 slot + gTTS) có chấp nhận được không.
- [ ] Xác nhận `TTS_VOICE` (Kore mặc định) vẫn áp dụng đúng cho các
      nhánh Gemini (REST/Live) — gTTS thì KHÔNG áp dụng được (giới hạn
      của gTTS, chỉ chọn theo mã ngôn ngữ).
- [ ] Nếu thấy pool nghiêng hẳn về 1-2 model live suốt (ít khi rơi
      xuống REST) — đúng theo thiết kế trọng số (`TTS_WEIGHTS` trong
      `core/gemini_pool.py`: live weight 5/4 >> REST weight 2/1), không
      phải bug; nếu bro muốn đổi tỷ lệ, nói em sửa trọng số.

## Rà soát 2026-09-15 (v0.7.8 — fix traceback thô "Task exception was never retrieved")

- [ ] 🔴 Deploy v0.7.8, xác nhận không còn thấy traceback thô "Task
      exception was never retrieved" trong log Railway (lỗi TTS
      fail/timeout thật vẫn hiện, chỉ gọn hơn qua log DEBUG).
- [ ] ⚠️ `PROJECT_STATE.md`/`ROADMAP_MASTER.md` đang thiếu mục ghi cho
      [0.7.6] (fix nhạc nền tự phát khi vắng người) và [0.7.7] (watchdog
      RAM, đào bằng chứng OOM) — 2 bản này làm ở phiên khác, chỉ
      CHANGELOG.md có ghi. Không thuộc phạm vi bản vá [0.7.8] nên chưa
      đụng vào — nếu bro muốn đồng bộ lại đầy đủ, nói em bổ sung riêng.

## Rà soát 2026-09-15 (v0.7.5 — fix thiếu "..." khi cắt tiêu đề tin trong danh sách digest)

- [ ] 🔴 Deploy v0.7.5, xác nhận lần đăng digest kế tiếp: tin bị cắt
      phải thấy "..." ở cuối dòng, tin ngắn (< 60 ký tự) thì giữ nguyên
      không có "..." thừa.

## Rà soát 2026-09-15 (v0.7.4 — bỏ fast-path thừa cho ảnh quảng cáo)

- [ ] 🔴 Deploy v0.7.4, xác nhận lần đăng digest kế tiếp có ảnh quảng
      cáo — hết log warning `[FastTelethon] Tải đa luồng thất bại`,
      ảnh vẫn tải + đăng kèm bình thường.
- [ ] 🔴 QUAN TRỌNG — bro gửi log khi kiếm được video quảng cáo thật để
      test: xác nhận video quảng cáo tải qua fast-path bình thường
      (KHÔNG lỗi tương tự ảnh) — hiện tại mới chỉ phân tích cấu trúc
      code (Document có `.size`, giống audio đã chạy tốt), CHƯA có log
      thật xác nhận 100%.

## Rà soát 2026-09-15 (v0.7.3 — lưới an toàn tự-rejoin khi tự đụng chính mình)

- [ ] 🔴 Deploy v0.7.3, đợi cơ hội bro lỡ tay bấm "Tham gia" bằng chính
      userbot lần nữa (hoặc test chủ động) — xác nhận trong vòng ~20s
      banner "Phát trực tiếp" tự bật lại, KHÔNG cần gõ `/reconnect` tay.
- [ ] Xác nhận `/stop` vẫn hoạt động bình thường (rời hẳn, KHÔNG bị poll
      mới tự kéo lại) — đúng ý muốn dừng thật, không hồi quy.
- [ ] Nếu vẫn còn treo im dù có bản này — nghĩa là nghi ngờ về nguyên
      nhân kỹ thuật gốc (Telegram không sinh update chuẩn) có thể sai,
      cần đào Railway Build/Deploy log sâu hơn lúc đó xảy ra.

## Rà soát 2026-09-15 (v0.7.2 — fix crash `_build_caption` do lỗi indentation)

- [ ] 🔴 Deploy v0.7.2, đợi lô 20 tin tiếp theo — xác nhận bản audio
      tổng hợp đăng thành công lên kênh, không còn crash
      `AttributeError: 'NewsDigestBuffer' object has no attribute
      '_build_caption'`.
- [ ] Sau khi confirm hết crash, quay lại theo dõi mục còn treo ở
      [0.7.1] bên dưới (câu giới thiệu chỉ đọc đầu+cuối, tỉ lệ lỗi TTS
      từng lô).

## Rà soát 2026-09-14 (v0.7.1 — sửa câu giới thiệu chỉ đầu+cuối)

- [x] ~~Userbot có quyền "Post messages"~~ — đã xác nhận OK, v0.7.0 đăng
      bài thành công thật (19/20 tin, ảnh chụp màn hình bro gửi xác nhận).
- [ ] 🔴 Deploy v0.7.1, nghe thử bản digest kế tiếp — xác nhận câu giới
      thiệu "giọng phát thanh viên..." giờ chỉ còn nghe đúng 2 lần (mở
      đầu + kết thúc audio), các tin ở giữa chỉ có tiếng chime phân cách,
      không còn bị lặp lại 20 lần như trước.
- [ ] Theo dõi tỉ lệ tin bị lỗi TTS trong mỗi lô (lô đầu 1/20 lỗi) — nếu
      tỉ lệ lỗi cao/lặp lại thường xuyên, báo lại để đào log tìm nguyên
      nhân cụ thể (không phải lỗi khẩn cấp, digest vẫn tự bỏ qua đúng tin
      lỗi và đăng phần còn lại bình thường).

## Rà soát 2026-09-14 (v0.7.0 — tính năng mới: bản tin audio tổng hợp)

- [ ] 🔴 QUAN TRỌNG NHẤT — kiểm tra TRƯỚC KHI deploy: userbot đã có
      quyền **"Post messages"** trong kênh đang chạy chưa? Trước giờ chỉ
      cần quyền đọc tin + quản lý voice chat, tính năng mới cần thêm
      quyền đăng bài. Thiếu quyền này thì digest sẽ luôn báo lỗi (không
      crash gì, nhưng cũng không đăng được).
- [ ] 🔴 Deploy v0.7.0, đợi đủ 20 tin vắn thật vào — xác nhận: (1) file
      audio MP3 lên đúng kênh, phát được, nghe thử chất lượng/tốc độ/
      chime giữa các tin; (2) tin nhắn danh sách 20 tin gửi riêng ngay
      sau, reply đúng vào tin audio; (3) `/status` hiển thị đúng tiến độ
      "X/20 tin đã gom".
- [ ] 🔴 Theo dõi vài lô đầu xem giọng đọc random có tự nhiên không (đặc
      biệt giọng phát thanh viên theo instruction mới) — nếu thấy giọng
      nào đọc tin tức nghe không hợp, báo lại để loại giọng đó khỏi pool
      random cho tính năng này.
- [ ] Cân nhắc thêm (chưa làm, đợi bro phản hồi thực tế trước): nếu batch
      size 20 tin thấy hoặc quá dày hoặc quá thưa so với tốc độ tin thực
      tế, có thể chỉnh `DIGEST_BATCH_SIZE` ở `core/news_digest.py` (hiện
      hardcode 20, dễ đổi thành config nếu cần tuỳ biến per-channel sau
      này).

## Rà soát 2026-09-13 (v0.6.14 — fix "đứng luôn" sau GeneratorExit)

- [ ] 🔴 QUAN TRỌNG NHẤT: Deploy v0.6.14, theo dõi qua vài ngày — lần
      tới log xuất hiện lại `GeneratorExit`/`Connection._recv_loop`, xác
      nhận app có TỰ HỒI PHỤC (đọc tin/phát nhạc tiếp bình thường sau vài
      giây tới vài phút) thay vì đứng im như trước. Đây là fix quan
      trọng nhất đợt này, không tái hiện được trong sandbox (phụ thuộc
      network thật) nên hoàn toàn dựa vào theo dõi thực tế của bro.
- [ ] 🔴 Nếu SAU KHI deploy v0.6.14 mà vẫn gặp "đứng luôn" y hệt (không
      tự hồi phục) — gửi lại log đầy đủ ngay thời điểm đó, khả năng
      nguyên nhân nằm sâu hơn ở tầng khác (không chỉ do
      connection_retries), cần điều tra tiếp.

## Rà soát 2026-09-13 (v0.6.13 — fix tự resume treo im)

- [ ] 🔴 QUAN TRỌNG NHẤT: Deploy v0.6.13, để vắng người tự pause (>15s),
      vào lại nghe thử — xác nhận tự resume trong ~20s. Lặp lại thêm 1-2
      chu kỳ vắng/vào lại nữa (đúng kịch bản lỗi cũ chỉ hỏng từ lần 2 trở
      đi) để chắc chắn không chỉ fix được lần đầu.
- [ ] 🔴 Theo dõi log xem event JOINED gốc (dòng "Có người vào nghe lại —
      đã resume." xuất hiện gần NGAY khi vào lại) có tự hoạt động lại
      được ở 1 số lần không, hay luôn phải đợi qua polling (~20s) — nếu
      luôn phải đợi polling thì xác nhận thêm nghi vấn pytgcalls không
      đẩy participant update khi call đang pause() native (xem CHANGELOG
      [0.6.13]).

## Rà soát 2026-09-12 (v0.6.11 — watchdog verify CPU host throttle)

- [ ] 🔴 QUAN TRỌNG NHẤT: Deploy v0.6.11, nghe tới lúc gặp khựng-tua-nhanh
      như mọi khi, RỒI xem log app đúng khung giờ đó có dòng
      `[EventLoopLag] Event loop bị đơ ...ms` không:
      - Có, trùng thời điểm → xác nhận chắc chắn do CPU host Railway bị
        giới hạn/throttle, KHÔNG phải lỗi code. Dừng hướng tối ưu audio
        pipeline, chuyển sang cân nhắc đổi host/nâng plan (xem thêm câu
        hỏi Render bro đang cân nhắc — cần so sánh thật trước khi
        chuyển, không đoán).
      - Không thấy, dù đang khựng → event loop KHÔNG bị đơ, vậy sự cố
        nằm ở tầng khác (NTgCalls xử lý riêng/mạng) — quay lại điều tra
        hướng khác, KHÔNG phải giới hạn CPU host.
      - Gửi log kèm khung giờ nghe khựng cho tao đối chiếu chính xác.

## Rà soát 2026-09-12 (v0.6.10 — fix auto-reconnect + tự phát hiện call bị đóng)

- [ ] 🔴 Deploy v0.6.10, thử lỡ tay tắt "Phát trực tiếp" bằng chính
      account userbot — xác nhận: (1) banner TỰ bật lại sau vài giây,
      KHÔNG cần bấm gì; (2) có nhận được DM báo "Voice chat kênh ... vừa
      bị đóng ngoài ý muốn — đã tự bật lại..."; (3) nếu vẫn còn tin trong
      hàng đợi thì kiểm tra tiếp có đọc lại bình thường không (sau khi
      rejoin xong không tự đọc tiếp queue, chỉ lên banner — hỏi lại bro
      nếu muốn tự đọc tiếp luôn thì cần mở rộng thêm).
- [ ] 🔴 Sau khi test tự động ở trên xong, thử bấm nút "🔄 Bật lại Phát
      trực tiếp" thủ công trong 1 trường hợp khác (mất mạng userbot rồi
      có lại chẳng hạn) — xác nhận nút vẫn hoạt động đúng.
- [ ] 🔴 QUAN TRỌNG: thử `/stop` và `/skip` như bình thường vài lần —
      xác nhận KHÔNG bị tự động rejoin lại ngay sau đó (đây là rủi ro
      chính của cơ chế mới nếu `_expected_leave` có bug — xem CHANGELOG
      [0.6.10]). Nếu thấy banner tự bật lại ngay sau `/stop` dù không
      muốn — báo ngay, đây sẽ là bug nghiêm trọng cần rollback gấp.

## Rà soát 2026-09-12 (v0.6.9 — giữ cache nhạc nền)

- [ ] 🔴 Deploy v0.6.9, restart app 1–2 lần, để hàng đợi tin rỗng → phát
      nhạc nền. Xác nhận: bài đã từng phát trước đó **không** phải
      download/convert lại (log không còn `[Perf] convert_file` cho bài
      đó, hoặc thời gian rất ngắn vì chỉ hit cache).
- [ ] 🔴 Nghe thử: hiện tượng khựng nhẹ + tua nhanh có giảm rõ so với
      trước khi giữ cache không (đặc biệt lần phát đầu sau restart).
- [ ] 🟡 Nếu vẫn còn khựng rõ trên Free tier → coi như giới hạn tài
      nguyên hosting, không tiếp tục tối ưu code theo hướng này.

## Rà soát 2026-09-12 (v0.6.8 — fix bug shutdown + dọn rác)

- [ ] 🔴 Deploy v0.6.8, restart/redeploy vài lần — xác nhận log Deploy
      KHÔNG còn xuất hiện `RuntimeError: coroutine ignored GeneratorExit`
      / `Connection._recv_loop` nữa (nghi ngờ do `VoiceManager.stop_all()`
      trước đây chưa từng chạy thật — xem CHANGELOG [0.6.8]). Nếu vẫn còn
      → gửi lại log đầy đủ, cần điều tra tiếp ở lớp khác.
- [ ] 🔴 Deploy v0.6.8, test lại toàn bộ menu (play/resume/skip/stop/pick
      1 bài trong danh sách/đổi giọng/tự pause khi vắng người) — xác nhận
      không đổi hành vi gì ngoài ý muốn sau khi thêm `_track_bg_task()`.
- [ ] 🔴 Bro gửi **Build Logs** (Railway, tab riêng — không phải Deploy
      Logs) của lần deploy gần nhất, đoạn cài đặt nix package — xác nhận
      `ffmpeg` có cài thành công không (nghi ngờ build/cache lỗi phía
      Railway, KHÔNG phải do `nixpacks.toml` sai — file này giữ nguyên
      bản đã verify trước đây, chưa đụng vào). Có thể thử trước "Clear
      cache and deploy" xem tự hết không.

## Rà soát 2026-09-12 (cập nhật sau v0.6.6)

- [ ] 🔴 Deploy v0.6.6, nghe thử nhạc nền + chime ở `PYTGCALLS_RATE=41000`
      (nâng từ 24000 vì bro báo âm thanh tối/đục sau fix 0.6.5) — xác
      nhận: (1) nhạc trong/sáng hơn rõ rệt so với 24000, (2) chime 3 nốt
      phát đúng tốc độ/tông (không còn bị trầm/chậm do bug desync
      `sound_effects.py` cũ), (3) hiện tượng khựng/tua nhanh KHÔNG quay
      lại ở rate mới (rủi ro chính khi nâng rate là tăng lại tải CPU).
      Nếu còn giật/lắc → tự hạ `core/audio_convert.py` dòng 19 xuống
      32000Hz (chỉ 1 dòng, mọi nơi khác tự đồng bộ theo) — xem CHANGELOG
      [0.6.6].

- [ ] 🔴 Deploy v0.6.5, nghe thử nhiều lượt (cả lúc đọc tin lẫn lúc phát
      nhạc nền) xem hiện tượng khựng-rồi-tua-nhanh có giảm hẳn/hết hẳn
      không (fix truyền đúng `audio_parameters` cho `MediaStream` thay
      vì để pytgcalls tự resample ngược lên 48kHz — xem CHANGELOG
      [0.6.5]).
- [ ] 🔴 Nếu SAU v0.6.5 vẫn còn khựng/tua nhanh: kiểm tra cgroup CPU
      throttling thật trên Railway — SSH/shell vào container chạy
      `cat /sys/fs/cgroup/cpu.stat` (hoặc `cpu.stat` v1) đúng lúc đang
      bị khựng, xem `nr_throttled`/`throttled_time` có tăng không. Nếu
      có → xác nhận đúng do CPU quota bị giới hạn cứng ở tầng hosting,
      cần nâng plan Railway (không phải lỗi code nữa).

- [ ] 🔴 Deploy v0.6.4, xoá biến env `BGMUSIC_URLS` khỏi Railway (không
      còn được code dùng nữa — xem CHANGELOG [0.6.4]).
- [ ] 🔴 Deploy v0.6.4, đăng thử 1 link nhạc mới (hoặc 1 file audio
      mới) vào kênh nhạc Telegram MÀ KHÔNG restart/redeploy app — xác
      nhận live listener nhận + phát được bài đó (verify mới chỉ có
      test giả lập, chưa có log Railway thật).
- [ ] 🔴 Deploy v0.6.4, thử đăng 1 tin có NHIỀU link nhạc gộp chung
      (mỗi link 1 dòng) — xác nhận cả 2/3 link đều được nhận vào pool,
      không chỉ link đầu tiên.

- [ ] 🔴 Deploy v0.6.3, rời hết voice chat (kể cả userbot vẫn còn trong
      call) xem sau ~15s có tự `pause()` không (banner "Phát trực tiếp"
      PHẢI còn nguyên, không được biến mất) — xem CHANGELOG [0.6.3].
- [ ] 🔴 Deploy v0.6.3, bấm "Tham gia" lại sau khi đã tự pause — xác nhận
      tự đọc/phát nhạc tiếp ĐÚNG CHỖ đã dừng (không phát lại từ đầu, không
      im lặng luôn không chạy lại).
- [ ] 🔴 Deploy v0.6.3, thử rời-vào lại NHANH (trong vòng 15s) xem có bị
      pause/resume nháy không mong muốn không (debounce phải chặn được).
- [ ] 🔴 Deploy v0.6.3, thử gửi tin mới đúng lúc đang pause vì vắng người
      — xác nhận tin đó bị bỏ hẳn (không đọc bù khi có người vào lại sau).

## Rà soát 2026-09-11

- [ ] 🔴 Deploy v0.6.2, xác nhận hết hẳn lỗi "Task was destroyed but it
      is pending" / `RuntimeError: aclose()...` lúc khởi động (fix
      `load_telegram_source()` giữ reference task fill-buffer qua
      `_kick_refill()` — xem CHANGELOG [0.6.2]). Phát hiện từ log Railway
      thật bro gửi, chưa có log SAU khi deploy bản fix.
- [ ] 🔴 Deploy v0.6.1, gắn thêm vài kênh cùng lúc (≥3), xác nhận không
      còn bị 429 dồn dập do trùng key giữa các kênh nữa (fix `_KeyPool`
      né key đang busy — xem CHANGELOG [0.6.1]). Chưa có log Railway thật
      xác nhận.

## Rà soát 2026-09-09 (bro xác nhận từng mục)

- [ ] 🔴 Deploy v0.6.0, nghe thật xem còn hiện tượng "khựng rồi tăng tốc
      như bắt kịp livestream" khi phát nhạc nền không (đã tách bước
      convert ffmpeg ra khỏi lúc đang prefetch/đang phát — xem CHANGELOG
      [0.6.0] mục 3). Nếu vẫn còn: cân nhắc giới hạn số kết nối song song
      của FastTelethon, hoặc nâng Railway plan (đang Free/Hobby CPU
      thấp/shared).
- [ ] 🔴 Deploy v0.6.0, xác nhận nhạc nền phát ĐÚNG THỨ TỰ round-robin,
      không còn nhảy/lặp bài (xem CHANGELOG [0.6.0] mục 1).
- [ ] 🔴 Deploy v0.5.7, xác nhận tiếng nhạc nền khi giảm `BGMUSIC_VOLUME`
      đã bớt "bí"/mất treble chưa (thử nghiệm bù `treble=g=4:f=8000` +
      `highpass=f=60` trong `convert_file_to_wav48k()` — đối phó AGC/
      noise-suppression phía Telegram, KHÔNG đảm bảo hết hẳn, có thể cần
      chỉnh lại `g=`/`f=`. Xem CHANGELOG [0.5.7]).
- [ ] 🔴 Deploy v0.5.6, xác nhận `BGMUSIC_VOLUME` chỉnh trên Railway
      (ví dụ 0.3) có hiệu lực thật — trước đó tiếng nhạc nền không nhỏ
      lại dù đổi env (nghi vấn `ffmpeg_parameters` của pytgcalls không có
      tác dụng, KHÔNG verify được claim này do sandbox không network —
      xem CHANGELOG [0.5.6]). Fix mới TỰ chạy ffmpeg bake volume, không
      phụ thuộc pytgcalls nữa. **Lưu ý khi test:** hiệu lực từ lần khởi
      động/deploy tiếp theo, không phải sửa xong nghe ngay giữa chừng.
- [ ] 🔴 Deploy v0.5.5, xác nhận hết hẳn hiện tượng khựng+dồn tiếng khi
      tin mới về giữa lúc đang phát nhạc nền (đã fix bỏ `voice.stop()`/
      leave+rejoin call — xem CHANGELOG [0.5.5], verify bằng log Railway
      thật bro gửi trước khi sửa).
- [ ] 🔴 Deploy v0.5.4, xác nhận âm lượng nhạc nền nghe vừa tai (đã fix
      bug giảm 2 lần, thực tế trước đây chỉ ~16% dù cấu hình 40% — xem
      CHANGELOG [0.5.4]). Set `BGMUSIC_VOLUME` trên Railway nếu muốn khác
      mặc định 0.40 (0.0–1.0), có hiệu lực ngay lần phát tiếp theo không
      cần xoá cache.
- [x] Đồng bộ lại docs (CHANGELOG/PROJECT_STATE/ROADMAP) cho khớp code
      thật — xem CHANGELOG [0.5.0]/[0.5.1].
- [x] Fix tiếng bíp chuyển tiếp phát NGAY rồi mới chờ TTS (khoảng lặng dài
      không đoán trước) → giờ chuẩn bị audio xong mới bíp + chờ cố định
      5s rồi đọc. Xem CHANGELOG [0.5.1]. **Còn 1 việc:** deploy thử nghe
      thật, xác nhận cảm giác liền mạch + tinh chỉnh lại mốc 5s nếu cần.
- [x] Fix InputPeer (`chat_id` bug) — bro xác nhận ĐÃ ổn qua log thật.
- [x] nixpacks.toml (ffmpeg) — bro xác nhận build/chạy lại bình thường,
      TỰ THEO DÕI thêm vài ngày, chưa cần AI làm gì tiếp (nguồn gốc thay
      đổi: Grok AI sửa, phiên Claude trước sửa đè gây lỗi rồi revert lại
      đúng bản Grok — xem CHANGELOG [0.5.0]).
- [x] Graceful shutdown / `STARTUP_DELAY_SECONDS` né `AuthKeyDuplicatedError`
      — bro xác nhận ĐÃ ổn.
- [x] ~~Đọc tin "nóng" ngắt ngang~~ — QUYẾT ĐỊNH KHÔNG LÀM (bro 09/09):
      thực tế app đọc hết tin khá nhanh nên không cần cơ chế ngắt ngang.
- [x] ~~Tóm tắt bài trước khi đọc~~ — QUYẾT ĐỊNH KHÔNG LÀM (bro 09/09):
      tin nguồn toàn tin vắn, không cần tóm tắt.
- [x] ~~Lọc/ưu tiên tin khi quá tải~~ — QUYẾT ĐỊNH KHÔNG LÀM (bro 09/09):
      giữ đọc tuần tự đơn giản, không cần tiêu chí ưu tiên (đã có gộp tin
      ở v0.5.0 để không bỏ tin khi dồn nhiều, coi như đủ).
- [ ] 🟡 Test đa kênh song song thật (≥2 kênh khác nhau /attach cùng lúc)
      — bro xác nhận CHƯA có điều kiện test, để đó chờ khi nào có.
- [ ] 🔴 Deploy v0.5.3, xác nhận nhạc nền nguồn Telegram hết hẳn hiện
      tượng nhảy bài sớm/tốc độ không ổn định (đã fix convert sang .wav
      + dọn cache mỗi lượt — xem CHANGELOG [0.5.3]). Đã verify convert +
      cleanup bằng ffmpeg/mock client thật trong sandbox, CHƯA verify với
      Telegram/Railway thật.

## Phase 1 — MVP, 1 account, N kênh của Zosh (code xong ở v0.1.0, CHƯA deploy)

- [x] Pipeline đầy đủ: fetch → queue → TTS → audio → voice chat.
- [x] 2 chế độ: đọc tuần tự / đọc bản tin được chọn.
- [x] Điều khiển qua DM (nút bấm).
- [x] Đa kênh song song trên 1 account (thiết kế + verify qua tài liệu).
- [ ] 🔴 Setup Railway project riêng + Redis riêng + Gemini API key.
- [ ] 🔴 Tạo Telethon session riêng (`tools/generate_session.py`), KHÔNG
      dùng chung với AI Voice Chat.
- [ ] 🔴 Test thật: `/attach` 1 kênh của Zosh, nghe thử cả 2 mode.
- [ ] 🔴 Test concurrency thật: 2 kênh của Zosh cùng lúc, xác nhận đọc
      song song không đá nhau (verify giả thuyết kiến trúc bằng thực tế).
- [x] Verify ffmpeg có sẵn trên Railway build image — KHÔNG có sẵn (log
      thật: `FileNotFoundError: 'ffmpeg'`), đã thêm `nixpacks.toml` để
      Nixpacks cài qua Nix (xem CHANGELOG [0.3.4]). CẦN deploy lại để
      xác nhận build log có cài `ffmpeg` thành công.
- [x] Đối chiếu API `pytgcalls` thật đang cài với code trong
      `voice_manager.py`, sửa nếu version lệch — đã fix `on_stream_end` →
      `on_update(filters.stream_end())` ở v0.2.1 (crash-loop trên Railway).
- [ ] 🔴 Theo dõi log Railway sau khi deploy v0.2.1: xác nhận không xuất
      hiện lỗi `ImportError: InputGroupCallSlug` (nghi vấn xung đột
      `telethon==1.36.0` × `py-tgcalls==2.3.3`, phát hiện trong sandbox khi
      verify fix trên — CHƯA thấy trong log Railway thật nên chưa sửa, xem
      PROJECT_STATE.md).
- [ ] 🔴 Test thật: bot join voice chat + phát audio + tự chuyển bài qua
      `on_stream_end` callback sau khi fix v0.2.1 (chưa có lần chạy thành
      công nào từ trước tới giờ).
- [ ] 🔴 Deploy v0.3.1, xác nhận hết crash-loop `FloodWaitError` khi
      restart container (xem CHANGELOG [0.3.1] + PROJECT_STATE) — nhớ set
      `BOT_SESSION` sau lần chạy đầu thành công.
- [x] Chính thức pin `telethon==1.43.2` vào `requirements.txt` (xem
      CHANGELOG [0.3.3]) — trước đó chỉ là đề xuất, chưa ghi vào file.
- [x] Xác nhận nút bấm `/menu` (`Button.inline` + callback) hoạt động
      đúng qua log Railway thật (traceback `_cmd_callback` = callback đã
      nhận được) — không còn nghi vấn "nút không hiện" nữa.
- [ ] 🔴 Test thật v0.3.0: tạo `BOT_TOKEN` qua @BotFather, set biến Railway,
      xác nhận `/menu` (DM cho BOT, không phải userbot) hiện đúng nút bấm
      và bấm nút hoạt động (play/pause/skip/mode/list/pick).
- [ ] 🔴 Deploy v0.3.11, xác nhận: (1) để hàng đợi trống 1 lúc rồi gửi tin
      mới vào kênh — tự đọc ngay, KHÔNG cần bấm Resume tay; (2) để bot tự
      đọc qua vài tin liên tiếp KHÔNG bấm nút gì — panel `/menu` tự cập
      nhật đúng tin đang đọc theo thời gian thực (xem CHANGELOG [0.3.11]).
- [ ] 🔴 Xác nhận version code thật đang chạy trên Railway KHỚP với bản
      zip bro gửi cho AI làm việc — có dấu hiệu lệch (xem CHANGELOG
      [0.3.12] + PROJECT_STATE). Nếu Railway có commit/deploy trực tiếp
      không qua zip gửi cho AI, cần đồng bộ lại để tránh fix nhầm nền.
- [ ] 🔴 Deploy v0.3.12, xác nhận panel `/menu` hiện đúng "Đang đọc" NGAY
      khi vừa mở, kể cả lúc mở giữa chừng 1 track đang phát dở.
- [ ] 🔴 Deploy v0.3.13, xác nhận "Phát trực tiếp" bật NGAY sau restart
      kể cả khi hàng đợi đang rỗng lúc đó (không cần đợi tin mới tới).
- [ ] 🔴 Deploy v0.3.14, xác nhận app không còn crash khi Telegram sự cố
      phía server (retry + log cảnh báo, không restart liên tục).
- [ ] 🔴 Deploy v0.4.0, thử cả 3 chế độ giọng đọc (Auto/Single/Dual) +
      vài mức tốc độ, đánh giá accent tiếng Việt có rõ rệt không, atempo
      ở tốc độ xa 1.0x có ảnh hưởng chất lượng âm thanh không.
- [ ] 🟡 `AttributeError: 'int' object has no attribute 'chat_id'` (log
      2026-09-07, lặp lại nhiều lần) — ĐÃ xác nhận KHÔNG phải do pin
      `ntgcalls==3.0.0b4` sai (log mới nhất in đúng
      `NTgCalls v3.0.0b4+dev.62d5919`, đúng bản đã pin) — đây là lỗi
      THẬT nằm trong chính bản `pytgcalls==3.0.0.dev2`/`ntgcalls==3.0.0b4`
      (bản dev/beta). Chưa chặn hoạt động (bài kế vẫn phát bình thường
      ngay sau đó) nên chưa xử lý, cần theo dõi thêm nếu gây hậu quả rõ
      hơn.

## Phase 2 — Multi-tenant "tự vận hành" (BYO session)
- [ ] Luồng cho user khác tự tạo session riêng qua bot (không chỉ chạy tay
      `generate_session.py` — cần UI/luồng OTP an toàn hơn nếu mở rộng cho
      người ngoài).
- [ ] `MODE_ACCOUNT=byo`: mỗi tenant 1 Telethon client riêng, quản lý N
      client đồng thời trong 1 process (hoặc tách process/container riêng
      mỗi tenant — cần quyết định khi tới phase này).
- [ ] Mã hoá lưu trữ session string của user khác (KHÔNG lưu plaintext).
- [ ] Cảnh báo rõ ràng cho user về rủi ro khi đưa session string cho bên
      thứ 3 custody.

## Phase 3 — Chế độ "dùng chung" mở cho kênh người khác
- [ ] Onboarding flow: hướng dẫn chủ kênh cấp đúng quyền `manage_call`.
- [ ] Giới hạn/gói dịch vụ nếu mở public (số kênh tối đa, tần suất đọc...).
- [ ] Theo dõi chi phí TTS (tỷ lệ theo ký tự) nếu số lượng kênh/tin tăng.

## Phase 4 — Tính năng dự kiến tiếp theo

Cập nhật 2026-09-09 — bro đã rà soát và chốt xong hầu hết, xem mục "Rà
soát 2026-09-09" ở đầu file để biết lý do từng quyết định.

- [x] **Điều chỉnh tốc độ đọc / đổi giọng đọc** — xong ở v0.4.0 (menu
      Auto/Single/Dual + accent + tốc độ theo từng kênh).
- [x] **Phát nhạc nền / audio quảng cáo giữa lúc không có bản tin** — xong
      (retroactive) ở v0.5.0 (`core/background_music.py`, nguồn URL hoặc
      kênh Telegram riêng, tự ngắt khi có tin mới, có tiếng chuyển tiếp).
- [x] ~~Đọc tin "nóng" ngắt ngang~~ — KHÔNG LÀM (bro 09/09: app đọc hết
      tin đủ nhanh, không cần ngắt ngang).
- [x] ~~Tóm tắt bài trước khi đọc~~ — KHÔNG LÀM (bro 09/09: tin nguồn toàn
      tin vắn, không cần tóm tắt).
- [x] ~~Lọc/ưu tiên tin khi quá tải~~ — KHÔNG LÀM (bro 09/09: giữ đọc tuần
      tự đơn giản; gộp tin ở v0.5.0 coi như đủ để không mất tin khi dồn).
- [ ] 🟡 **Test đa kênh song song thật** — kiến trúc đã hỗ trợ từ đầu
      (`ChannelManager`, xem Phase 1) nhưng CHƯA test thật với ≥2 kênh tin
      khác nhau `/attach` cùng lúc — bro xác nhận CHƯA có điều kiện test,
      để đó chờ khi nào có.

## Ý tưởng chưa quyết định, để đó
(Trống.)
