/*
 * hqlist_inject.js — Frida hook for binary hqList|2501 injection.
 * Uses rpc.exports for reliable multi-command support.
 */

var B64_ALPH = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
function bytesToBase64(bytes) {
    var result = '';
    for (var i = 0; i < bytes.length; i += 3) {
        var a = bytes[i], b = i+1 < bytes.length ? bytes[i+1] : 0, c = i+2 < bytes.length ? bytes[i+2] : 0;
        var triplet = (a << 16) | (b << 8) | c;
        result += B64_ALPH.charAt((triplet >> 18) & 0x3F);
        result += B64_ALPH.charAt((triplet >> 12) & 0x3F);
        result += i+1 < bytes.length ? B64_ALPH.charAt((triplet >> 6) & 0x3F) : '=';
        result += i+2 < bytes.length ? B64_ALPH.charAt(triplet & 0x3F) : '=';
    }
    return result;
}

// State
var HQ_SSL_PTR = null;
var SEQ_NUM = 0;

var libssl = null;
try { libssl = Process.getModuleByName('libssl.so'); } catch(e) {}
var SSL_WRITE_ADDR = libssl ? libssl.findExportByName('SSL_write') : null;
var SSL_READ_ADDR = libssl ? libssl.findExportByName('SSL_read') : null;

/* --- SSL_write: capture hqList request to get SSL ptr + sequence --- */
if (SSL_WRITE_ADDR) {
    Interceptor.attach(SSL_WRITE_ADDR, {
        onEnter: function(args) {
            this.sslPtr = args[0];
            var len = parseInt(args[2]);
            if (len < 5 || len > 50000) return;

            try {
                var raw = args[1].readByteArray(len);
                if (!raw) return;
                var bytes = new Uint8Array(raw);

                if (bytes[0] !== 0x40 || bytes.length < 20) return;

                var cmd = (bytes[5] << 8) | bytes[6];
                if (cmd !== 2501) return;

                var sid = '';
                for (var i = 0; i < bytes.length - 6; i++) {
                    if (bytes[i] === 0x0a && bytes[i+1] === 0x06) {
                        var candidate = '';
                        for (var j = 0; j < 6; j++)
                            candidate += String.fromCharCode(bytes[i+2+j]);
                        if (candidate.match(/^\d{6}$/)) { sid = candidate; break; }
                    }
                }
                if (sid) {
                    HQ_SSL_PTR = this.sslPtr;
                    SEQ_NUM = bytes[4];
                    send('HQLIST_BIN: sid=' + sid + ' seq=' + SEQ_NUM);
                }
            } catch(e) {}
        }
    });
}

/* --- SSL_read: capture hqList responses --- */
if (SSL_READ_ADDR) {
    Interceptor.attach(SSL_READ_ADDR, {
        onEnter: function(args) { this.buf = args[1]; this.num = parseInt(args[2]); },
        onLeave: function(retval) {
            var nread = retval.toInt32();
            if (nread <= 0 || !this.buf) return;
            try {
                var raw = this.buf.readByteArray(nread);
                if (!raw) return;
                var bytes = new Uint8Array(raw);
                if (bytes.length < 10) return;

                var str = '';
                for (var i = 0; i < bytes.length && i < 300; i++)
                    str += String.fromCharCode(bytes[i]);

                if (str.indexOf('hqList') >= 0 && str.indexOf('2501') >= 0) {
                    var b64 = bytesToBase64(Array.prototype.slice.call(bytes, 0, Math.min(bytes.length, 60000)));
                    var m = str.match(/hqList\|[^:]+:\d+\/\d+-\d+\/(\d{6})/);
                    send('HQLIST_RSP: sid=' + (m ? m[1] : 'unknown') + ' len=' + nread + ' b64=' + b64);
                }
            } catch(e) {}
        }
    });
}

/* --- Injection queue --- */
var injectQueue = [];
var processing = false;
var paused = false;  // Set true on SSL failure, cleared on new HQLIST_BIN

function processNext() {
    if (processing || injectQueue.length === 0 || paused) return;
    processing = true;
    try {
        var job = injectQueue.shift();
        var fn = new NativeFunction(SSL_WRITE_ADDR, 'int', ['pointer', 'pointer', 'int']);
        var ret = fn(job.sslPtr, job.buf, job.len);
        send('SENT: sid=' + job.sid + ' ret=' + ret);
    } catch(e) {
        paused = true;
        send('ERR_SEND:' + e + ' paused');
    } finally {
        processing = false;
    }
    if (injectQueue.length > 0 && !paused)
        setTimeout(processNext, 3);
}

/* --- rpc.exports: reliable multi-command API --- */
rpc.exports = {
    sendhqlist: function(sids) {
        if (!HQ_SSL_PTR) return 'ERR: no SSL';
        if (paused) return 'ERR: paused';

        var count = 0;
        for (var si = 0; si < sids.length; si++) {
            var sid = sids[si];
            if (typeof sid !== 'string' || !sid.match(/^\d{6}$/)) continue;

            var sidBytes = [];
            for (var i = 0; i < 6; i++)
                sidBytes.push(i < sid.length ? sid.charCodeAt(i) : 0x30);

            SEQ_NUM = (SEQ_NUM + 1) & 0xFF;

            var body = [0x0a, 0x06].concat(sidBytes).concat([0x10, 0x06, 0x18, 0x01, 0x38, 0x1e]);
            var totalLen = 10 + body.length;
            var pkt = [0x40, 0x00, totalLen, 0x00, SEQ_NUM];
            pkt = pkt.concat([0x09, 0xc5, 0x00, 0x00, 0x03, 0x02, 0x09, 0xc5]);
            pkt = pkt.concat(body);

            var buf = Memory.alloc(pkt.length);
            for (var bi = 0; bi < pkt.length; bi++)
                buf.add(bi).writeU8(pkt[bi]);

            injectQueue.push({ sid: sid, sslPtr: HQ_SSL_PTR, buf: buf, len: pkt.length });
            count++;
        }

        if (!processing && injectQueue.length > 0 && !paused)
            setTimeout(processNext, 1);

        return 'OK queued=' + count;
    },

    status: function() {
        return JSON.stringify({
            ssl: !!HQ_SSL_PTR,
            seq: SEQ_NUM,
            qlen: injectQueue.length,
            processing: processing,
            paused: paused
        });
    },

    reset: function() {
        paused = false;
        return 'OK';
    }
};

send('HQ_INJECT_READY');
