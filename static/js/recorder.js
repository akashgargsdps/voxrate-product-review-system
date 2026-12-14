(function () {
	const MAX_SECONDS = 8.0;
	const TARGET_SAMPLE_RATE = 16000;
	const SILENCE_THRESHOLD = 0.018;
	const TRAILING_SILENCE_MS = 1800;

	const startBtn = document.getElementById("startBtn");
	const stopBtn = document.getElementById("stopBtn");
	const cancelBtn = document.getElementById("cancelBtn");
	const statusMsg = document.getElementById("statusMsg");
	const statusBadge = document.getElementById("statusBadge");
	const timerEl = document.getElementById("timerText");
	const meterFill = document.getElementById("micMeterFill");
	const waveBars = document.getElementById("waveBars");
	const micOrb = document.getElementById("micOrb");
	const autoStopToggle = document.getElementById("autoStopToggle");
	const productNameInput = document.getElementById("productNameInput");
	const resultBox = document.getElementById("voiceResult");
	const serverMicLink = document.getElementById("serverMicLink");

	if (!startBtn) {
		return;
	}

	const barElements = waveBars ? Array.from(waveBars.querySelectorAll(".wave-bar")) : [];

	let audioCtx = null;
	let mediaStream = null;
	let sourceNode = null;
	let processorNode = null;
	let recordedChunks = [];
	let recording = false;
	let startTime = 0;
	let timerInterval = null;
	let heardSpeech = false;
	let lastSpeechTime = 0;

	function resetWaveBars() {
		if (waveBars) {
			waveBars.classList.remove("listening");
		}
		barElements.forEach(function (bar) {
			bar.style.height = "8px";
		});
	}

	function updateWaveBars(input) {
		if (!barElements.length) {
			return;
		}
		const step = Math.max(1, Math.floor(input.length / barElements.length));
		for (let i = 0; i < barElements.length; i++) {
			let peak = 0;
			const start = i * step;
			const end = Math.min(input.length, start + step);
			for (let j = start; j < end; j++) {
				const absVal = Math.abs(input[j]);
				if (absVal > peak) peak = absVal;
			}
			const height = Math.max(8, Math.min(54, Math.round(8 + peak * 190)));
			barElements[i].style.height = height + "px";
		}
	}

	function setUIState(state, message) {
		statusMsg.textContent = message;
		if (state === "idle") {
			startBtn.disabled = false;
			stopBtn.disabled = true;
			cancelBtn.disabled = true;
			meterFill.style.width = "0%";
			timerEl.textContent = "0.0s / " + MAX_SECONDS.toFixed(1) + "s";
			if (micOrb) micOrb.classList.remove("mic-pulse-active");
			if (statusBadge) {
				statusBadge.textContent = "Ready";
				statusBadge.className = "inline-flex items-center gap-1.5 rounded-full bg-slate-800 px-3 py-1 text-xs font-medium text-slate-300 ring-1 ring-white/10";
			}
			resetWaveBars();
		} else if (state === "listening") {
			startBtn.disabled = true;
			stopBtn.disabled = false;
			cancelBtn.disabled = false;
			if (micOrb) micOrb.classList.add("mic-pulse-active");
			if (waveBars) waveBars.classList.add("listening");
			if (statusBadge) {
				statusBadge.textContent = "Listening Live";
				statusBadge.className = "inline-flex items-center gap-1.5 rounded-full bg-sky-500/20 px-3 py-1 text-xs font-semibold text-sky-300 ring-1 ring-sky-400/40";
			}
		} else if (state === "processing") {
			startBtn.disabled = true;
			stopBtn.disabled = true;
			cancelBtn.disabled = true;
			meterFill.style.width = "0%";
			if (micOrb) micOrb.classList.remove("mic-pulse-active");
			if (statusBadge) {
				statusBadge.textContent = "Analysing...";
				statusBadge.className = "inline-flex items-center gap-1.5 rounded-full bg-indigo-500/20 px-3 py-1 text-xs font-semibold text-indigo-300 ring-1 ring-indigo-400/40";
			}
			resetWaveBars();
		}
	}

	function cleanupAudio() {
		recording = false;
		if (timerInterval) {
			clearInterval(timerInterval);
			timerInterval = null;
		}
		if (processorNode) {
			processorNode.disconnect();
			processorNode.onaudioprocess = null;
			processorNode = null;
		}
		if (sourceNode) {
			sourceNode.disconnect();
			sourceNode = null;
		}
		if (mediaStream) {
			mediaStream.getTracks().forEach(function (track) {
				track.stop();
			});
			mediaStream = null;
		}
		if (audioCtx) {
			audioCtx.close().catch(function () {});
			audioCtx = null;
		}
	}

	function downsampleBuffer(buffer, inputRate, outputRate) {
		if (outputRate === inputRate) {
			return buffer;
		}
		const ratio = inputRate / outputRate;
		const newLength = Math.round(buffer.length / ratio);
		const result = new Float32Array(newLength);
		let offsetResult = 0;
		let offsetBuffer = 0;
		while (offsetResult < result.length) {
			const nextOffsetBuffer = Math.round((offsetResult + 1) * ratio);
			let accum = 0;
			let count = 0;
			for (let i = offsetBuffer; i < nextOffsetBuffer && i < buffer.length; i++) {
				accum += buffer[i];
				count++;
			}
			result[offsetResult] = count > 0 ? accum / count : 0;
			offsetResult++;
			offsetBuffer = nextOffsetBuffer;
		}
		return result;
	}

	function encodeWav(chunks, inputSampleRate) {
		let totalLength = 0;
		for (let i = 0; i < chunks.length; i++) {
			totalLength += chunks[i].length;
		}
		const merged = new Float32Array(totalLength);
		let offset = 0;
		for (let i = 0; i < chunks.length; i++) {
			merged.set(chunks[i], offset);
			offset += chunks[i].length;
		}

		const samples = downsampleBuffer(merged, inputSampleRate, TARGET_SAMPLE_RATE);
		const buffer = new ArrayBuffer(44 + samples.length * 2);
		const view = new DataView(buffer);

		function writeString(pos, str) {
			for (let i = 0; i < str.length; i++) {
				view.setUint8(pos + i, str.charCodeAt(i));
			}
		}

		writeString(0, "RIFF");
		view.setUint32(4, 36 + samples.length * 2, true);
		writeString(8, "WAVE");
		writeString(12, "fmt ");
		view.setUint32(16, 16, true);
		view.setUint16(20, 1, true);
		view.setUint16(22, 1, true);
		view.setUint32(24, TARGET_SAMPLE_RATE, true);
		view.setUint32(28, TARGET_SAMPLE_RATE * 2, true);
		view.setUint16(32, 2, true);
		view.setUint16(34, 16, true);
		writeString(36, "data");
		view.setUint32(40, samples.length * 2, true);

		let byteOffset = 44;
		for (let i = 0; i < samples.length; i++) {
			const s = Math.max(-1, Math.min(1, samples[i]));
			view.setInt16(byteOffset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
			byteOffset += 2;
		}

		return new Blob([view], { type: "audio/wav" });
	}

	function escapeHtml(text) {
		const div = document.createElement("div");
		div.textContent = text;
		return div.innerHTML;
	}

	function toneClasses(tone) {
		if (tone === "positive") {
			return "bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-400/30";
		}
		if (tone === "negative") {
			return "bg-rose-500/15 text-rose-300 ring-1 ring-rose-400/30";
		}
		return "bg-slate-500/20 text-slate-200 ring-1 ring-slate-400/30";
	}

	function renderStarsSvg(rating) {
		let html = '<div class="inline-flex items-center gap-1" aria-label="' + rating + ' out of 5 stars">';
		for (let i = 1; i <= 5; i++) {
			const fillRatio = Math.max(0, Math.min(1, rating - (i - 1)));
			const pct = Math.round(fillRatio * 100);
			const gradId = "voice-star-" + i + "-" + Math.random().toString(36).slice(2, 7);
			html +=
				'<svg viewBox="0 0 24 24" class="h-5 w-5">' +
				"<defs><linearGradient id='" + gradId + "'>" +
				'<stop offset="' + pct + '%" stop-color="#facc15" />' +
				'<stop offset="' + pct + '%" stop-color="#334155" />' +
				"</linearGradient></defs>" +
				'<path fill="url(#' + gradId + ')" d="M12 2.25l2.92 5.91 6.53.95-4.72 4.6 1.11 6.5L12 17.14l-5.84 3.07 1.11-6.5-4.72-4.6 6.53-.95L12 2.25z"/>' +
				"</svg>";
		}
		html += "</div>";
		return html;
	}

	function renderResult(data) {
		resultBox.hidden = false;
		if (!data.ok) {
			resultBox.innerHTML =
				'<div class="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">' +
				escapeHtml(data.error || "Analysis failed.") +
				"</div>";
			return;
		}

		const posPct = (data.scores.pos * 100).toFixed(1);
		const neuPct = (data.scores.neu * 100).toFixed(1);
		const negPct = (data.scores.neg * 100).toFixed(1);

		let avgHtml = "";
		if (data.product_summary) {
			avgHtml =
				'<p class="mt-2 text-xs text-slate-400">Product Average: <span class="font-semibold text-slate-200">' +
				data.product_summary.avg_rating +
				" / 5</span> across " +
				data.product_summary.review_count +
				(data.product_summary.review_count === 1 ? " review" : " reviews") +
				"</p>";
		}

		let breakdownHtml = "";
		if (data.sentence_breakdown && data.sentence_breakdown.length > 1) {
			breakdownHtml = '<div class="mt-5 border-t border-white/10 pt-4"><h4 class="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">Sentence Breakdown</h4><div class="space-y-2">';
			data.sentence_breakdown.forEach(function (item) {
				breakdownHtml +=
					'<div class="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-white/5 px-3 py-2 text-sm">' +
					'<span class="text-slate-200">' + escapeHtml(item.text) + "</span>" +
					'<span class="rounded-full px-2.5 py-0.5 text-xs font-semibold ' + toneClasses(item.tone) + '">' +
					item.rating + "/5 &middot; " + escapeHtml(item.label) +
					"</span></div>";
			});
			breakdownHtml += "</div></div>";
		}

		resultBox.innerHTML =
			'<div class="rounded-2xl border border-white/10 bg-slate-900/90 p-5 shadow-xl">' +
			'<div class="flex flex-wrap items-center justify-between gap-3">' +
			'<div class="flex flex-wrap items-center gap-2">' +
			'<span class="rounded-full bg-sky-500/15 px-3 py-1 text-xs font-semibold text-sky-300 ring-1 ring-sky-400/30">' + escapeHtml(data.product_name) + "</span>" +
			'<span class="rounded-full px-3 py-1 text-xs font-semibold ' + toneClasses(data.tone) + '">' + escapeHtml(data.sentiment_label) + "</span>" +
			"</div>" +
			'<div class="inline-flex items-center gap-2.5 rounded-full bg-amber-400/10 px-3.5 py-1.5 ring-1 ring-amber-400/30">' +
			renderStarsSvg(data.rating) +
			'<span class="text-sm font-bold text-amber-300">' + data.rating + " / 5</span>" +
			"</div>" +
			"</div>" +
			avgHtml +
			'<blockquote class="mt-4 rounded-xl border border-white/10 bg-slate-950/60 p-4 text-sm leading-relaxed text-slate-100">"' +
			escapeHtml(data.sentence) + '"</blockquote>' +
			'<div class="mt-4 space-y-2.5 text-xs">' +
			'<div class="grid grid-cols-[64px_1fr_44px] items-center gap-3"><span class="text-slate-400">Positive</span><div class="h-2 overflow-hidden rounded-full bg-slate-800"><div class="score-bar-fill h-full rounded-full bg-emerald-400" style="width:' + posPct + '%"></div></div><span class="text-right font-medium text-slate-200">' + posPct + "%</span></div>" +
			'<div class="grid grid-cols-[64px_1fr_44px] items-center gap-3"><span class="text-slate-400">Neutral</span><div class="h-2 overflow-hidden rounded-full bg-slate-800"><div class="score-bar-fill h-full rounded-full bg-slate-400" style="width:' + neuPct + '%"></div></div><span class="text-right font-medium text-slate-200">' + neuPct + "%</span></div>" +
			'<div class="grid grid-cols-[64px_1fr_44px] items-center gap-3"><span class="text-slate-400">Negative</span><div class="h-2 overflow-hidden rounded-full bg-slate-800"><div class="score-bar-fill h-full rounded-full bg-rose-400" style="width:' + negPct + '%"></div></div><span class="text-right font-medium text-slate-200">' + negPct + "%</span></div>" +
			"</div>" +
			breakdownHtml +
			'<div class="mt-5 flex flex-wrap gap-3">' +
			'<a href="/?product=' + encodeURIComponent(data.product_name) + '" class="inline-flex items-center rounded-xl bg-white/10 px-4 py-2 text-xs font-semibold text-white ring-1 ring-white/15 transition hover:bg-white/15">View All Reviews for ' + escapeHtml(data.product_name) + "</a>" +
			"</div>" +
			"</div>";
	}

	async function stopAndAnalyze() {
		if (!recording) {
			return;
		}
		const sampleRate = audioCtx ? audioCtx.sampleRate : 44100;
		const chunksCopy = recordedChunks.slice();
		cleanupAudio();

		if (!chunksCopy.length || !heardSpeech) {
			setUIState("idle", "No voice detected. Speak closer to the mic and try again.");
			renderResult({
				ok: false,
				error: "No voice signal was captured. Check that your browser microphone is unmuted.",
			});
			return;
		}

		setUIState("processing", "Transcribing voice and computing 5-star rating...");
		const wavBlob = encodeWav(chunksCopy, sampleRate);
		const formData = new FormData();
		formData.append("audio", wavBlob, "recording.wav");
		formData.append("product_name", productNameInput ? productNameInput.value.trim() : "");

		const controller = new AbortController();
		const timeoutId = setTimeout(function () {
			controller.abort();
		}, 15000);

		try {
			const resp = await fetch("/api/analyze-audio", {
				method: "POST",
				body: formData,
				signal: controller.signal,
			});
			const data = await resp.json();
			renderResult(data);
			if (data.ok) {
				document.dispatchEvent(new CustomEvent("voxrate:review-added", { detail: data }));
			}
			setUIState(
				"idle",
				data.ok ? "Rating ready! Click Start Listening to record another review." : "Ready to try again."
			);
		} catch (err) {
			const msg =
				err.name === "AbortError"
					? "Request timed out after 15 seconds. Please check your connection and try again."
					: "Upload failed: " + err.message;
			renderResult({ ok: false, error: msg });
			setUIState("idle", "Ready to try again.");
		} finally {
			clearTimeout(timeoutId);
		}
	}

	async function startListening() {
		if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
			renderResult({
				ok: false,
				error: "Browser microphone access is unavailable here. Use Server Mic Capture or Text Review.",
			});
			return;
		}

		resultBox.hidden = true;
		recordedChunks = [];
		heardSpeech = false;

		try {
			mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
		} catch (err) {
			renderResult({
				ok: false,
				error: "Microphone permission denied or unavailable: " + err.message,
			});
			setUIState("idle", "Allow microphone access in your browser to record.");
			return;
		}

		const AudioContextClass = window.AudioContext || window.webkitAudioContext;
		audioCtx = new AudioContextClass();
		sourceNode = audioCtx.createMediaStreamSource(mediaStream);
		processorNode = audioCtx.createScriptProcessor(4096, 1, 1);

		recording = true;
		startTime = Date.now();
		lastSpeechTime = startTime;
		setUIState("listening", "Listening... speak your review clearly. Click Stop & Rate when done.");

		processorNode.onaudioprocess = function (event) {
			if (!recording) {
				return;
			}
			const input = event.inputBuffer.getChannelData(0);
			recordedChunks.push(new Float32Array(input));
			updateWaveBars(input);

			let sumSquares = 0;
			for (let i = 0; i < input.length; i++) {
				sumSquares += input[i] * input[i];
			}
			const rms = Math.sqrt(sumSquares / input.length);
			const pct = Math.min(100, Math.round(rms * 550));
			meterFill.style.width = pct + "%";

			const now = Date.now();
			if (rms >= SILENCE_THRESHOLD) {
				heardSpeech = true;
				lastSpeechTime = now;
			}

			if (autoStopToggle && autoStopToggle.checked && heardSpeech && now - lastSpeechTime >= TRAILING_SILENCE_MS) {
				stopAndAnalyze();
			}
		};

		const silentGain = audioCtx.createGain();
		silentGain.gain.value = 0;
		sourceNode.connect(processorNode);
		processorNode.connect(silentGain);
		silentGain.connect(audioCtx.destination);

		timerInterval = setInterval(function () {
			if (!recording) {
				return;
			}
			const elapsed = (Date.now() - startTime) / 1000;
			timerEl.textContent = Math.min(elapsed, MAX_SECONDS).toFixed(1) + "s / " + MAX_SECONDS.toFixed(1) + "s";
			if (elapsed >= MAX_SECONDS) {
				stopAndAnalyze();
			}
		}, 100);
	}

	startBtn.addEventListener("click", startListening);
	stopBtn.addEventListener("click", stopAndAnalyze);
	cancelBtn.addEventListener("click", function () {
		cleanupAudio();
		setUIState("idle", "Recording cancelled.");
	});

	if (serverMicLink) {
		serverMicLink.addEventListener("click", function () {
			const prod = productNameInput ? productNameInput.value.trim() : "";
			if (prod) {
				serverMicLink.href = "/my-link/?product_name=" + encodeURIComponent(prod);
			}
			setUIState("processing", "Listening via server microphone (max 6 seconds)...");
		});
	}
})();
