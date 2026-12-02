(function () {
    'use strict';

    const FACE_API_SCRIPT_URL = 'https://cdn.jsdelivr.net/npm/@vladmandic/face-api@1.7.15/dist/face-api.js';
    const FACE_API_MODEL_URL = 'https://cdn.jsdelivr.net/npm/@vladmandic/face-api@1.7.15/model';

    let scriptPromise = null;
    let modelsPromise = null;

    function loadScript(src) {
        if (window.faceapi) {
            return Promise.resolve(window.faceapi);
        }
        if (scriptPromise) {
            return scriptPromise;
        }
        scriptPromise = new Promise((resolve, reject) => {
            const script = document.createElement('script');
            script.src = src;
            script.async = true;
            script.crossOrigin = 'anonymous';
            script.onload = () => {
                if (window.faceapi) {
                    resolve(window.faceapi);
                } else {
                    scriptPromise = null;
                    reject(new Error('No se pudo inicializar el motor facial.'));
                }
            };
            script.onerror = () => {
                scriptPromise = null;
                reject(new Error('No se pudo cargar el motor de reconocimiento facial. Revisa tu conexión a Internet.'));
            };
            document.head.appendChild(script);
        });
        return scriptPromise;
    }

    async function ensureModels(onStatus) {
        if (modelsPromise) {
            return modelsPromise;
        }
        modelsPromise = (async () => {
            if (onStatus) {
                onStatus('Cargando modelos de reconocimiento facial (solo la primera vez)...', 'info');
            }
            const faceapi = await loadScript(FACE_API_SCRIPT_URL);
            await Promise.all([
                faceapi.nets.tinyFaceDetector.loadFromUri(FACE_API_MODEL_URL),
                faceapi.nets.faceLandmark68TinyNet.loadFromUri(FACE_API_MODEL_URL),
                faceapi.nets.faceRecognitionNet.loadFromUri(FACE_API_MODEL_URL),
            ]);
            return faceapi;
        })().catch((error) => {
            modelsPromise = null;
            throw error;
        });
        return modelsPromise;
    }

    function stopCamera(videoEl) {
        if (!videoEl) return;
        const stream = videoEl.srcObject;
        if (stream && typeof stream.getTracks === 'function') {
            stream.getTracks().forEach((track) => track.stop());
        }
        videoEl.srcObject = null;
    }

    async function startCamera(videoEl, facingMode) {
        if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function') {
            throw new Error('Tu navegador no permite abrir la cámara aquí. Usa el botón de foto.');
        }
        stopCamera(videoEl);
        let stream;
        try {
            stream = await navigator.mediaDevices.getUserMedia({
                video: {
                    facingMode: { ideal: facingMode || 'environment' },
                    width: { ideal: 640 },
                    height: { ideal: 480 },
                },
                audio: false,
            });
        } catch (primaryError) {
            stream = await navigator.mediaDevices.getUserMedia({
                video: true,
                audio: false,
            });
        }
        videoEl.setAttribute('playsinline', '');
        videoEl.playsInline = true;
        videoEl.muted = true;
        videoEl.autoplay = true;
        videoEl.srcObject = stream;
        await new Promise((resolve) => {
            if (videoEl.readyState >= 1) {
                resolve();
            } else {
                videoEl.addEventListener('loadedmetadata', () => resolve(), { once: true });
            }
        });
        await videoEl.play();
        return stream;
    }

    function drawScaledSource(source, sourceWidth, sourceHeight, maxSide) {
        const scale = Math.min(1, maxSide / Math.max(sourceWidth, sourceHeight));
        const width = Math.max(1, Math.round(sourceWidth * scale));
        const height = Math.max(1, Math.round(sourceHeight * scale));
        const canvas = document.createElement('canvas');
        canvas.width = width;
        canvas.height = height;
        const ctx = canvas.getContext('2d');
        ctx.drawImage(source, 0, 0, width, height);
        return canvas;
    }

    function renderDetectionPreview(sourceCanvas, box, previewCanvas) {
        if (!previewCanvas) return;
        previewCanvas.width = sourceCanvas.width;
        previewCanvas.height = sourceCanvas.height;
        const ctx = previewCanvas.getContext('2d');
        ctx.drawImage(sourceCanvas, 0, 0);
        if (box) {
            ctx.strokeStyle = '#14b8a6';
            ctx.lineWidth = Math.max(3, Math.round(sourceCanvas.width / 120));
            ctx.strokeRect(box.x, box.y, box.width, box.height);
        }
        previewCanvas.hidden = false;
    }

    async function extractDescriptorFromCanvas(canvas, previewCanvas, options) {
        const opts = options || {};
        const faceapi = await ensureModels(opts.onStatus);
        const detectorOptions = new faceapi.TinyFaceDetectorOptions({
            inputSize: 320,
            scoreThreshold: 0.45,
        });
        const detections = await faceapi
            .detectAllFaces(canvas, detectorOptions)
            .withFaceLandmarks(true)
            .withFaceDescriptors();

        if (!detections.length) {
            return {
                ok: false,
                error: 'No se detectó ningún rostro. Acerca un poco más la cara, mira al frente y revisa la luz.',
            };
        }

        let selected = detections[0];
        if (detections.length > 1) {
            if (!opts.allowMultiplePickLargest) {
                return {
                    ok: false,
                    error: 'Se detectaron varios rostros. Asegúrate de que solo aparezca el invitado en cuadro.',
                };
            }
            selected = detections.reduce((best, current) => {
                const bestArea = best.detection.box.width * best.detection.box.height;
                const currentArea = current.detection.box.width * current.detection.box.height;
                return currentArea > bestArea ? current : best;
            });
        }

        renderDetectionPreview(canvas, selected.detection.box, previewCanvas);
        const descriptor = Array.from(selected.descriptor, (value) => Number(value.toFixed(6)));
        return { ok: true, descriptor };
    }

    async function extractDescriptorFromVideo(videoEl, previewCanvas, options) {
        if (!videoEl || !videoEl.videoWidth || !videoEl.videoHeight) {
            return { ok: false, error: 'La cámara todavía está iniciando. Intenta de nuevo en un segundo.' };
        }
        const canvas = drawScaledSource(videoEl, videoEl.videoWidth, videoEl.videoHeight, 640);
        return extractDescriptorFromCanvas(canvas, previewCanvas, options);
    }

    async function extractDescriptorFromFile(file, previewCanvas, options) {
        if (!file) {
            return { ok: false, error: 'No se seleccionó ninguna imagen.' };
        }
        const objectUrl = URL.createObjectURL(file);
        try {
            const img = await new Promise((resolve, reject) => {
                const el = new Image();
                el.onload = () => resolve(el);
                el.onerror = () => reject(new Error('No se pudo leer la imagen seleccionada.'));
                el.src = objectUrl;
            });
            const canvas = drawScaledSource(img, img.naturalWidth || img.width, img.naturalHeight || img.height, 720);
            return await extractDescriptorFromCanvas(canvas, previewCanvas, options);
        } finally {
            URL.revokeObjectURL(objectUrl);
        }
    }

    function initCaptureWidget(rootEl) {
        if (!rootEl || rootEl.dataset.faceInit === '1') return;
        rootEl.dataset.faceInit = '1';

        const descriptorInput = rootEl.querySelector('[data-face-descriptor]');
        const clearInput = rootEl.querySelector('[data-face-clear]');
        const statusEl = rootEl.querySelector('[data-face-status]');
        const badgeEl = rootEl.querySelector('[data-face-badge]');
        const videoWrap = rootEl.querySelector('[data-face-video-wrap]');
        const videoEl = rootEl.querySelector('[data-face-video]');
        const previewCanvas = rootEl.querySelector('[data-face-preview]');
        const openCameraBtn = rootEl.querySelector('[data-face-open-camera]');
        const captureBtn = rootEl.querySelector('[data-face-capture]');
        const switchBtn = rootEl.querySelector('[data-face-switch]');
        const closeBtn = rootEl.querySelector('[data-face-close]');
        const cameraFileInput = rootEl.querySelector('[data-face-camera-file]');
        const takePhotoBtn = rootEl.querySelector('[data-face-take-photo-btn]');
        const galleryFileInput = rootEl.querySelector('[data-face-gallery-file]') || rootEl.querySelector('[data-face-file]');
        const uploadBtn = rootEl.querySelector('[data-face-upload-btn]');
        const removeBtn = rootEl.querySelector('[data-face-remove]');

        let facingMode = 'environment';
        let hasExisting = rootEl.dataset.hasFace === '1';

        function setStatus(message, tone) {
            if (!statusEl) return;
            statusEl.textContent = message;
            statusEl.dataset.tone = tone || 'info';
            statusEl.hidden = !message;
        }

        function updateBadge(state) {
            if (!badgeEl) return;
            if (state === 'ready') {
                badgeEl.textContent = 'Rostro listo para guardar';
                badgeEl.dataset.state = 'ready';
                if (removeBtn) removeBtn.hidden = false;
            } else if (state === 'saved') {
                badgeEl.textContent = 'Rostro registrado';
                badgeEl.dataset.state = 'saved';
                if (removeBtn) removeBtn.hidden = false;
            } else {
                badgeEl.textContent = 'Sin rostro registrado';
                badgeEl.dataset.state = 'empty';
                if (removeBtn) removeBtn.hidden = true;
            }
        }

        function closeCamera() {
            stopCamera(videoEl);
            if (videoWrap) videoWrap.hidden = true;
            if (captureBtn) captureBtn.hidden = true;
            if (switchBtn) switchBtn.hidden = true;
            if (closeBtn) closeBtn.hidden = true;
            if (openCameraBtn) openCameraBtn.hidden = false;
        }

        async function openCamera() {
            try {
                if (openCameraBtn) openCameraBtn.disabled = true;
                setStatus('Abriendo cámara y preparando reconocimiento facial...', 'info');
                await Promise.all([
                    startCamera(videoEl, facingMode),
                    ensureModels(setStatus),
                ]);
                if (videoWrap) videoWrap.hidden = false;
                if (captureBtn) captureBtn.hidden = false;
                if (switchBtn) switchBtn.hidden = false;
                if (closeBtn) closeBtn.hidden = false;
                if (openCameraBtn) openCameraBtn.hidden = true;
                setStatus('Centra el rostro del invitado y toca "Capturar rostro".', 'info');
            } catch (error) {
                closeCamera();
                setStatus(error.message || 'No se pudo abrir la cámara. Puedes usar "Tomar foto" o "Subir imagen".', 'error');
            } finally {
                if (openCameraBtn) openCameraBtn.disabled = false;
            }
        }

        async function handleSelectedImageFile(file, triggerBtn, inputEl) {
            if (!file) return;
            if (triggerBtn) triggerBtn.disabled = true;
            try {
                setStatus('Analizando imagen...', 'info');
                const result = await extractDescriptorFromFile(file, previewCanvas, {
                    allowMultiplePickLargest: false,
                    onStatus: setStatus,
                });
                if (!result.ok) {
                    setStatus(result.error, 'error');
                    return;
                }
                descriptorInput.value = JSON.stringify(result.descriptor);
                if (clearInput) clearInput.value = '0';
                hasExisting = true;
                updateBadge('ready');
                setStatus('Rostro capturado desde la imagen. Guarda el invitado para activar su check-in facial.', 'success');
                closeCamera();
            } catch (error) {
                setStatus(error.message || 'No se pudo procesar la imagen.', 'error');
            } finally {
                if (triggerBtn) triggerBtn.disabled = false;
                if (inputEl) inputEl.value = '';
            }
        }

        if (openCameraBtn) {
            openCameraBtn.addEventListener('click', openCamera);
        }

        if (switchBtn) {
            switchBtn.addEventListener('click', async () => {
                facingMode = facingMode === 'environment' ? 'user' : 'environment';
                await openCamera();
            });
        }

        if (closeBtn) {
            closeBtn.addEventListener('click', () => {
                closeCamera();
                setStatus('', 'info');
            });
        }

        if (captureBtn) {
            captureBtn.addEventListener('click', async () => {
                captureBtn.disabled = true;
                try {
                    setStatus('Analizando rostro...', 'info');
                    const result = await extractDescriptorFromVideo(videoEl, previewCanvas, {
                        allowMultiplePickLargest: false,
                        onStatus: setStatus,
                    });
                    if (!result.ok) {
                        setStatus(result.error, 'error');
                        return;
                    }
                    descriptorInput.value = JSON.stringify(result.descriptor);
                    if (clearInput) clearInput.value = '0';
                    hasExisting = true;
                    updateBadge('ready');
                    setStatus('Rostro capturado. Guarda el invitado para activar su check-in facial.', 'success');
                    closeCamera();
                } catch (error) {
                    setStatus(error.message || 'Ocurrió un error al analizar el rostro.', 'error');
                } finally {
                    captureBtn.disabled = false;
                }
            });
        }

        if (takePhotoBtn && cameraFileInput) {
            takePhotoBtn.addEventListener('click', () => cameraFileInput.click());
            cameraFileInput.addEventListener('change', () => {
                const file = cameraFileInput.files && cameraFileInput.files[0];
                handleSelectedImageFile(file, takePhotoBtn, cameraFileInput);
            });
        }

        if (uploadBtn && galleryFileInput) {
            uploadBtn.addEventListener('click', () => galleryFileInput.click());
            galleryFileInput.addEventListener('change', () => {
                const file = galleryFileInput.files && galleryFileInput.files[0];
                handleSelectedImageFile(file, uploadBtn, galleryFileInput);
            });
        }

        if (removeBtn) {
            removeBtn.addEventListener('click', () => {
                descriptorInput.value = '';
                if (clearInput) clearInput.value = '1';
                hasExisting = false;
                if (previewCanvas) previewCanvas.hidden = true;
                updateBadge('empty');
                setStatus('Se quitará el perfil facial al guardar.', 'info');
            });
        }

        window.addEventListener('pagehide', closeCamera);
        updateBadge(hasExisting ? 'saved' : 'empty');
    }

    window.CheckInFace = {
        ensureModels,
        startCamera,
        stopCamera,
        extractDescriptorFromVideo,
        extractDescriptorFromFile,
        initCaptureWidget,
    };

    document.addEventListener('DOMContentLoaded', () => {
        document.querySelectorAll('[data-face-widget]').forEach(initCaptureWidget);
    });
})();
