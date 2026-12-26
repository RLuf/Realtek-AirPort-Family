/* SPDX-License-Identifier: GPL-2.0 OR BSD-3-Clause */
#include <IOKit/80211/IO80211Controller.h>
#include <IOKit/80211/IO80211VirtualInterface.h>
#include <IOKit/80211/apple80211_ioctl.h>

#include "RTW88AWDLManager.hpp"
#include "RTW88IEEE80211.hpp"
#include <kern/clock.h>
#include <mach/mach_time.h>

namespace {
template <typename R> struct AWDLResult {
    R value{};
    template <typename F> void call(F &f) { value = f(); }
    R get() { return value; }
};
template <> struct AWDLResult<void> {
    template <typename F> void call(F &f) { f(); }
    void get() {}
};
// IOWorkLoop's gate is recursive. runAction also handles callers outside the
// workloop without reaching into protected APIs or introducing a second lock.
template <typename R, typename F>
R awdlGated(IOWorkLoop *loop, OSObject *owner, F fn)
{
    if (!loop) return fn();
    struct Task { F function; AWDLResult<R> result; } task{fn, {}};
    loop->runAction([](OSObject *, void *arg, void *, void *, void *) -> IOReturn {
        auto *task = static_cast<Task *>(arg);
        task->result.call(task->function);
        return kIOReturnSuccess;
    }, owner, &task);
    return task.result.get();
}
}

RTW88AWDLManager::~RTW88AWDLManager()
{
    reset();
}

bool RTW88AWDLManager::init(RTW88IEEE80211 *backend, IOWorkLoop *workLoop,
                              IOService *owner, IOTimerEventSource::Action action)
{
    if (!backend || !workLoop || !owner || !action)
        return false;
    _backend = backend;
    _workLoop = workLoop;
    _owner = owner;
    _timer = IOTimerEventSource::timerEventSource(owner, action);
    _txBuffer = (uint8_t *)IOMalloc(RTW88AWDL::MaxFrame);
    if (!_timer || !_txBuffer) return false;
    if (_workLoop->addEventSource(_timer) != kIOReturnSuccess) return false;
    _timerAttached = true;
    _radioSuspended = true;
    _syncEnabled = true;
    _p2pEnabled = false;
    _electionMetric = 0;
    _electionId = 0;
    _masterChannel = 0;
    _secondaryMasterChannel = 0;
    _presenceMode = 0;
    _syncState = 0;
    _actionFrameTxMode = 0;
    _minRate = 0;
    _deviceCapabilities = 0;
    memcpy(_bssid, RTW88AWDL::BSSID, sizeof(_bssid));
    _peerRegistrations = 0;
    publishStats();
    return true;
}

void RTW88AWDLManager::scheduleDiscovery()
{
    /* This is the only timer arm allowed before awdl0 exists.  The controller
     * calls it only after en0 has completed powerOn + super::enable.  Once the
     * VIF exists, normal arm() requires both the VIF and an unsuspended radio. */
    if (_timer && _timerAttached && !_radioSuspended && _syncEnabled)
        _timer->setTimeoutMS(25);
}

void RTW88AWDLManager::suspendForPowerTransition()
{
    return awdlGated<void>(_workLoop, _owner, [&]() -> void {
        _radioSuspended = true;
        if ((_backend != nullptr))
            _backend->restoreSTAChannelAfterAWDL();
        if (_timer)
            _timer->cancelTimeout();
        flushData();
        flushActions();
        _nextActionUS = _nextPSFUS = 0;
        _lastMIFEAW = 0;
        _lastMIFEAWValid = false;
        _nextSocialSweepUS = 0;
        _awdlHoldUntilUS = 0;
        _rxTSFValid = _rxTSFOffsetValid = false; _rxTSFLastLow = 0; _rxTSFHigh = 0;
        _rxTSFOffsetUS = _rxTSFLastExtended = _rxTSFLastHostStampUS = 0;
        publishStats();
    });
}

void RTW88AWDLManager::resumeAfterPowerTransition()
{
    return awdlGated<void>(_workLoop, _owner, [&]() -> void {
        _radioSuspended = false;
        if (!_syncEnabled)
            return;
        const uint64_t now = nowUS();
        /* Deep sleep/hibernate invalidates AWDL peer clocks and election
         * relationships even if IO80211 keeps the VIF object alive. Reacquire
         * synchronization instead of resuming stale peer timing. */
        invalidatePeerSyncState(now);
        if (!_airTemplate) _fallbackDeadlineUS = now + 1500000ULL;
        _nextActionUS = _nextPSFUS = 0;
        _lastMIFEAW = 0;
        _lastMIFEAWValid = false;
        _nextSocialSweepUS = 0;
        _rxTSFValid = _rxTSFOffsetValid = false; _rxTSFLastLow = 0; _rxTSFHigh = 0;
        _rxTSFOffsetUS = _rxTSFLastExtended = _rxTSFLastHostStampUS = 0;
        publishStats();
        arm(_airTemplate ? 1 : 25);
    });
}

void RTW88AWDLManager::reset()
{
    return awdlGated<void>(_workLoop, _owner, [&]() -> void {
    /* Never release the backend while AWDL still owns the single PHY.  The
     * STA must be back on its AP channel before the AWDL manager disappears. */
    if ((_backend != nullptr)) _backend->restoreSTAChannelAfterAWDL();
    if (_timer) {
        _timer->cancelTimeout();
        if (_timerAttached && _workLoop) _workLoop->removeEventSource(_timer);
        _timer->release(); _timer = nullptr; _timerAttached = false;
    }
    flushData();
    flushActions();
    if (_airTemplate) { IOFree(_airTemplate, _airTemplateLength); _airTemplate = nullptr; }
    _airTemplateLength = 0;
    _nativeSchedule = false; _masterSeenUS = 0;
    _appleControlMask = 0; _lastAppleControlUS = 0; _vifEnabledUS = 0; _fallbackDeadlineUS = 0;
    _nextActionUS = _nextPSFUS = 0; _lastMIFEAW = 0; _lastMIFEAWValid = false;
    _nextSocialSweepUS = 0; _socialSweeps = 0; _discoverySocialIndex = 0; _discoveryChannel = 6;
    _awdlHoldUntilUS = 0; _activeEAWVisits = _activeEAWTxHolds = _activeEAWRxHolds = 0;
    _nullSlotStaRestores = 0;
    _peerSlotResets = _peerTableDrops = 0;
    _observedMasterChannel = 0; _nextAWChannel = 0; _masterChannelRaw = 0;
    _lastActionRxUS = 0; _mifRx = 0; _versionRx = 0;
    _rxTSFValid = _rxTSFOffsetValid = false; _rxTSFLastLow = 0; _rxTSFHigh = 0;
    _rxTSFOffsetUS = _rxTSFLastExtended = _rxTSFLastHostStampUS = 0;
    _rxTSFSamples = _rxTSFResets = _rxTSFLastDelayUS = 0;
    _mifPeersObserved = 0; _versionPeersObserved = 0;
    if (_txBuffer) { IOFree(_txBuffer, RTW88AWDL::MaxFrame); _txBuffer = nullptr; }
    _owner = nullptr;
    bzero(_peers, sizeof(_peers));
    _awdlInterface = nullptr;
    _p2pInterface = nullptr;
    _backend = nullptr;
    _workLoop = nullptr;
    _radioSuspended = true;
    _syncEnabled = true;
    _p2pEnabled = false;
    _electionMetric = 0;
    _electionId = 0;
    _masterChannel = 0;
    _secondaryMasterChannel = 0;
    _presenceMode = 0;
    _syncState = 0;
    _actionFrameTxMode = 0;
    _minRate = 0;
    _deviceCapabilities = 0;
    memcpy(_bssid, RTW88AWDL::BSSID, sizeof(_bssid));
    _peerRegistrations = 0;
    bzero(_syncChannelSequence, sizeof(_syncChannelSequence));
    _syncChannelSequenceLength = 0;
    _availabilityWindowLength = 0;
    _availabilityWindowPeriod = 0;
    _extensionLength = 0;
    _synchronizationFramePeriod = 0;
    _syncParamsValid = false;
    if (_syncTemplate) {
        IOFree(_syncTemplate, _syncTemplateLength);
        _syncTemplate = nullptr;
        _syncTemplateLength = 0;
    }
    });
}

void RTW88AWDLManager::setVirtualInterface(UInt role, IO80211VirtualInterface *interface)
{
    return awdlGated<void>(_workLoop, _owner, [&]() -> void {
    if (role == APPLE80211_VIF_AWDL) {
        _awdlInterface = interface;
        const uint64_t now = nowUS();
        _vifEnabledUS = now;
        _fallbackDeadlineUS = now + 1500000ULL;
        _appleControlMask |= kAppleCtlVIF;
        _lastAppleControlUS = now;
        /* AirportItlwm's useful lesson is lifecycle/control ownership: give
         * IO80211 a grace period to provide its AWDL template/sequence before
         * falling back to our OpenAWDL-derived bootstrap. */
        publishStats();
        arm(_airTemplate ? 1 : 25);
    }
    else if (role >= APPLE80211_VIF_P2P_DEVICE && role <= APPLE80211_VIF_P2P_GO)
        _p2pInterface = interface;
    });
}

void RTW88AWDLManager::clearVirtualInterface(IO80211VirtualInterface *interface)
{
    return awdlGated<void>(_workLoop, _owner, [&]() -> void {
    if (_awdlInterface == interface) {
        if ((_backend != nullptr)) _backend->restoreSTAChannelAfterAWDL();
        _awdlInterface = nullptr;
        if (_timer) _timer->cancelTimeout();
        flushData();
        flushActions();
        _fallbackDeadlineUS = 0;
        _awdlHoldUntilUS = 0;
        publishStats();
    }
    if (_p2pInterface == interface)
        _p2pInterface = nullptr;
    });
}

void RTW88AWDLManager::noteAppleControl(uint32_t bit)
{
    awdlGated<void>(_workLoop, _owner, [&]() -> void {
        _appleControlMask |= bit;
        _lastAppleControlUS = nowUS();
        publishStats();
        arm(1);
    });
}

IOReturn RTW88AWDLManager::setSyncChannelSequence(const void *data, uint32_t length)
{
    return awdlGated<IOReturn>(_workLoop, _owner, [&]() -> IOReturn {
        if (!data || length < 16 || length > sizeof(_syncChannelSequence))
            return kIOReturnBadArgument;
        bzero(_syncChannelSequence, sizeof(_syncChannelSequence));
        memcpy(_syncChannelSequence, data, length);
        _syncChannelSequenceLength = length;
        _appleControlMask |= kAppleCtlChannelSequence;
        _lastAppleControlUS = nowUS();

        // Individual Apple controls are staged. Only a complete parsed action
        // commits timing and channels together, including the on-air template.
        // Changing just _action here left the cached Apple frame advertising
        // another schedule and reinterpreted the existing clock epoch.
        publishStats();
        arm(1);
        return kIOReturnSuccess;
    });
}

void RTW88AWDLManager::setPresenceMode(uint32_t v)
{
    awdlGated<void>(_workLoop, _owner, [&]() -> void {
        _presenceMode = v;
        _appleControlMask |= kAppleCtlPresence;
        _lastAppleControlUS = nowUS();
        publishStats(); arm(1);
    });
}

void RTW88AWDLManager::setSyncParams(uint32_t awLen, uint32_t awPeriod,
                                      uint32_t extLen, uint32_t syncPeriod)
{
    awdlGated<void>(_workLoop, _owner, [&]() -> void {
        _availabilityWindowLength = awLen;
        _availabilityWindowPeriod = awPeriod;
        _extensionLength = extLen;
        _synchronizationFramePeriod = syncPeriod;
        _syncParamsValid = true;
        _appleControlMask |= kAppleCtlSyncParams;
        _lastAppleControlUS = nowUS();
        publishStats();
        arm(1);
    });
}

void RTW88AWDLManager::setBSSID(const uint8_t *bssid)
{
    if (bssid) memcpy(_bssid, bssid, sizeof(_bssid));
}

void RTW88AWDLManager::getBSSID(uint8_t *bssid) const
{
    if (bssid) memcpy(bssid, _bssid, sizeof(_bssid));
}

uint8_t RTW88AWDLManager::chooseSocialChannel(uint16_t preferred) const
{
    static const uint8_t socials[3] = { 6, 44, 149 };
    if (socialIndex(preferred) >= 0 && _backend->supportsAWDLChannel(preferred))
        return (uint8_t)preferred;
    const uint16_t backendPreferred = _backend->preferredAWDLSocialChannel();
    if (socialIndex(backendPreferred) >= 0 && _backend->supportsAWDLChannel(backendPreferred))
        return (uint8_t)backendPreferred;
    for (uint8_t ch : socials)
        if (_backend->supportsAWDLChannel(ch)) return ch;
    return 0;
}

uint8_t RTW88AWDLManager::nextSocialChannel(uint8_t current) const
{
    static const uint8_t socials[3] = { 6, 44, 149 };
    int start = socialIndex(current);
    if (start < 0) start = 0;
    for (int step = 1; step <= 3; ++step) {
        const uint8_t ch = socials[(start + step) % 3];
        if (_backend->supportsAWDLChannel(ch)) return ch;
    }
    return chooseSocialChannel();
}

void RTW88AWDLManager::buildLocalDiscoverySequence(RTW88AWDL::Sequence &sequence, uint8_t preferred) const
{
    sequence = RTW88AWDL::Sequence();
    sequence.count = 16;
    sequence.stride = 4;

    /* Advertise only availability that the single RTL PHY can actually keep.
     * OWL's idle sequence uses four concrete EAWs (0, 8, 9, 10) and nulls in
     * the rest.  Our old fallback advertised all sixteen EAWs as available,
     * then physically visited only the short common window; Apple peers were
     * therefore entitled to transmit while the RTL had already returned to
     * the infrastructure AP.  Keep the same sparse shape and rotate only the
     * 5 GHz social channel.  Once a sync peer is elected its real sequence is
     * adopted. All advertised non-null EAWs are honored in full, including
     * during discovery, before we have received that peer's first MIF. */
    const uint8_t ch2 = _backend->supportsAWDLChannel(6) ? 6 : chooseSocialChannel(preferred);
    uint8_t ch5 = 0;
    if ((preferred == 44 || preferred == 149) && _backend->supportsAWDLChannel(preferred))
        ch5 = preferred;
    else if (_backend->supportsAWDLChannel(149))
        ch5 = 149;
    else if (_backend->supportsAWDLChannel(44))
        ch5 = 44;
    if (!ch5) ch5 = ch2;
    const uint8_t slot8 = ch2 ? ch2 : ch5;
    if (!ch5 || !slot8) return;

    sequence.channel[0]  = ch5;
    sequence.channel[8]  = slot8;
    sequence.channel[9]  = ch5;
    sequence.channel[10] = ch5;
}

void RTW88AWDLManager::invalidatePeerSyncState(uint64_t now)
{
    bzero(_peers, sizeof(_peers));
    _masterSeenUS = 0; _lastActionRxUS = 0;
    _observedMasterChannel = 0; _nextAWChannel = 0;
    _syncPeerSequenceActive = false;
    bzero(_syncPeerMac, sizeof(_syncPeerMac));
    _mifPeersObserved = _versionPeersObserved = 0;
    if (_nativeSchedule && RTW88AWDL::unicast(_localAddress)) {
        memcpy(_action.master, _localAddress, 6);
        memcpy(_action.syncAddress, _localAddress, 6);
        _action.height = 0; _action.masterCounter = 0; _action.masterMetric = 60;
        _action.awPeriod = 16; _action.presence = 4; _action.commonLength = 16;
        buildLocalDiscoverySequence(_action.sequence, (uint8_t)_masterChannel);
        _clock.epochUS = now; _clock.epochAW = 0;
        _clock.periodTU = _action.awPeriod; _clock.presence = _action.presence;
    }
}

void RTW88AWDLManager::setMasterChannel(uint32_t v)
{
    awdlGated<void>(_workLoop, _owner, [&]() -> void {
        _masterChannelRaw = v;
        /* 0xff is a private-ABI sentinel, not IEEE channel 255. Keep the last
         * concrete channel (or peer-observed fallback) rather than poisoning
         * System Information and the scheduler with the sentinel. */
        if (!isConcreteChannel(v) || !_backend->supportsAWDLChannel((uint16_t)v)) {
            if (_owner && isConcreteChannel(v))
                _owner->setProperty("AWDL_UNSUPPORTED_MASTER_CHANNEL", (uint64_t)v, 32);
            publishStats();
            return;
        }
        _masterChannel = v;
        /* Master channel is a preference/hint, not permission to collapse
         * all 16 availability slots onto one channel. Keep a complete local
         * discovery sequence so peers on the other social band can rendezvous. */
        if (_nativeSchedule && !_syncPeerSequenceActive && socialIndex((uint16_t)v) >= 0) {
            buildLocalDiscoverySequence(_action.sequence, (uint8_t)v);
            _discoveryChannel = (uint8_t)v;
            _discoverySocialIndex = (uint8_t)socialIndex((uint16_t)v);
            _lastMIFEAWValid = false; _nextPSFUS = 0;
            publishStats(); arm(1);
        }
    });
}

IOReturn RTW88AWDLManager::setSyncFrameTemplate(const void *payload, uint32_t length, bool fromIO80211)
{
    return awdlGated<IOReturn>(_workLoop, _owner, [&]() -> IOReturn {
    RTW88AWDL::Action parsed;
    if (!RTW88AWDL::parseAction((const uint8_t *)payload, length, parsed)) {
        if (_owner) _owner->setProperty("AWDL_TEMPLATE_REJECTED_LENGTH", (uint64_t)length, 32);
        return kIOReturnBadArgument;
    }
    const uint32_t prefix = parsed.actionOffset ? 0 : 24;
    if (length + prefix > RTW88AWDL::MaxFrame) return kIOReturnNoSpace;
    if (!RTW88AWDL::unicast(_localAddress)) return kIOReturnNotReady;
    uint8_t *raw = (uint8_t *)IOMalloc(length);
    uint8_t *air = (uint8_t *)IOMalloc(length + prefix);
    if (!raw || !air) {
        if (raw) IOFree(raw, length);
        if (air) IOFree(air, length + prefix);
        return kIOReturnNoMemory;
    }
    memcpy(raw, payload, length);
    if (prefix) {
        bzero(air, 24); air[0] = 0xd0;
        memset(air + 4, 0xff, 6);
        memcpy(air + 16, RTW88AWDL::BSSID, 6);
    }
    memcpy(air + prefix, payload, length);
    memcpy(air + 10, _localAddress, 6);
    RTW88AWDL::Action normalized;
    RTW88AWDL::Clock clock;
    if (!RTW88AWDL::parseAction(air, length + prefix, normalized) ||
        !clock.set(normalized, nowUS())) {
        IOFree(raw, length); IOFree(air, length + prefix);
        return kIOReturnBadArgument;
    }
    if (_syncTemplate) IOFree(_syncTemplate, _syncTemplateLength);
    if (_airTemplate) IOFree(_airTemplate, _airTemplateLength);
    _syncTemplate = raw; _syncTemplateLength = length;
    _airTemplate = air; _airTemplateLength = length + prefix;
    _action = normalized; _clock = clock; _nextActionUS = 0; _nextPSFUS = 0;
    _lastMIFEAW = 0; _lastMIFEAWValid = false;
    _nativeSchedule = !fromIO80211; _masterSeenUS = 0;
    _fallbackDeadlineUS = 0;
    if (fromIO80211) {
        _syncPeerSequenceActive = false;
        bzero(_syncPeerMac, sizeof(_syncPeerMac));
        _appleControlMask |= kAppleCtlTemplate;
        _lastAppleControlUS = nowUS();
        _nextSocialSweepUS = 0;
    }
    if (_owner) _owner->setProperty("AWDL_TEMPLATE_READY", kOSBooleanTrue);
    publishStats();
    arm(1);
    return kIOReturnSuccess;
    });
}

IOReturn RTW88AWDLManager::copySyncFrameTemplate(void *payload, uint32_t *length) const
{
    return awdlGated<IOReturn>(_workLoop, _owner, [&]() -> IOReturn {
    if (!payload || !length)
        return kIOReturnBadArgument;
    if (!_syncTemplate || !_syncTemplateLength)
        return kIOReturnNotReady;

    /* Treat *length as the caller-provided capacity.  The old code copied the
     * whole saved template unconditionally, which could overflow an IO80211
     * buffer if a smaller payload was supplied on GET. */
    const uint32_t capacity = *length;
    *length = _syncTemplateLength;
    if (capacity < _syncTemplateLength)
        return kIOReturnNoSpace;

    memcpy(payload, _syncTemplate, _syncTemplateLength);
    return kIOReturnSuccess;
    });
}

void RTW88AWDLManager::notePeerTrafficRegistration(bool active)
{
    if (active)
        ++_peerRegistrations;
    else if (_peerRegistrations)
        --_peerRegistrations;
}

uint64_t RTW88AWDLManager::nowUS()
{
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns / 1000;
}

uint64_t RTW88AWDLManager::hostTimeForRxTSF(uint32_t tsfLow, bool valid, uint64_t hostNow)
{
    /* rtw88 supplies the receive TSF in ieee80211_rx_status::mactime. AWDL
     * synchronization is tied to the actual receive instant, not to when the
     * interrupt/workloop eventually handles the frame. Extend the 32-bit TSF
     * and map it into the mach_absolute_time domain using the minimum observed
     * host-minus-TSF offset (the sample with the least software latency). */
    if (!valid) return hostNow;

    if (!_rxTSFValid) {
        _rxTSFValid = true;
        _rxTSFLastLow = tsfLow;
        _rxTSFHigh = 0;
    } else {
        const uint32_t last = _rxTSFLastLow;
        if (tsfLow < last && (last - tsfLow) > 0x80000000U)
            _rxTSFHigh += (1ULL << 32);
        _rxTSFLastLow = tsfLow;
    }

    uint64_t extended = _rxTSFHigh | (uint64_t)tsfLow;
    uint64_t candidateOffset = hostNow >= extended ? hostNow - extended : 0;
    if (!_rxTSFOffsetValid) {
        _rxTSFOffsetValid = true;
        _rxTSFOffsetUS = candidateOffset;
    } else if (candidateOffset < _rxTSFOffsetUS) {
        _rxTSFOffsetUS = candidateOffset;
    }

    uint64_t mapped = extended + _rxTSFOffsetUS;
    uint64_t delay = hostNow >= mapped ? hostNow - mapped : UINT64_MAX;
    if (mapped > hostNow || delay > 50000ULL) {
        /* Power/firmware transitions can discontinuously move the MAC TSF.
         * Recalibrate instead of turning that jump into a bogus AWDL phase. */
        _rxTSFHigh = 0;
        extended = tsfLow;
        _rxTSFOffsetUS = hostNow >= extended ? hostNow - extended : 0;
        mapped = hostNow;
        delay = 0;
        ++_rxTSFResets;
    }

    _rxTSFLastExtended = extended;
    _rxTSFLastHostStampUS = mapped;
    _rxTSFLastDelayUS = (uint32_t)(delay > UINT32_MAX ? UINT32_MAX : delay);
    ++_rxTSFSamples;
    return mapped;
}

void RTW88AWDLManager::arm(uint32_t milliseconds)
{
    if (_timer && !_radioSuspended && _syncEnabled && _awdlInterface)
        _timer->setTimeoutMS(milliseconds);
}

void RTW88AWDLManager::setSyncEnabled(bool enabled)
{
    return awdlGated<void>(_workLoop, _owner, [&]() -> void {
    _syncEnabled = enabled;
    publishStats();
    if (!enabled) {
        if ((_backend != nullptr)) _backend->restoreSTAChannelAfterAWDL();
        if (_timer) _timer->cancelTimeout();
        flushData();
        flushActions();
        _awdlHoldUntilUS = 0;
    } else {
        const uint64_t now = nowUS();
        /* Deep sleep/hibernate invalidates AWDL peer clocks and election
         * relationships even if IO80211 keeps the VIF object alive. Reacquire
         * synchronization instead of resuming stale peer timing. */
        invalidatePeerSyncState(now);
        if (!_airTemplate) _fallbackDeadlineUS = now + 1500000ULL;
        _nextActionUS = _nextPSFUS = 0;
        _lastMIFEAW = 0; _lastMIFEAWValid = false;
        arm(_airTemplate ? 1 : 25);
    }
    });
}

void RTW88AWDLManager::setLocalAddress(const uint8_t *mac)
{
    return awdlGated<void>(_workLoop, _owner, [&]() -> void {
    if (!mac || !RTW88AWDL::unicast(mac)) return;
    memcpy(_localAddress, mac, 6);
    if ((_backend != nullptr)) _backend->setAWDLAddress(mac);
    if (_airTemplate) memcpy(_airTemplate + 10, mac, 6);
    if (_nativeSchedule) {
        memcpy(_action.master,mac,6);memcpy(_action.syncAddress,mac,6);
        _action.height=0;_action.masterCounter=0;_action.masterMetric=60;_masterSeenUS=0;
    }
    if (!_airTemplate && _awdlInterface) {
        const uint64_t now = nowUS();
        if (!_fallbackDeadlineUS) _fallbackDeadlineUS = now + 1500000ULL;
        arm(25);
    }
    });
}

void RTW88AWDLManager::bootstrapNative()
{
    if (_airTemplate || !_awdlInterface || !_syncEnabled || !RTW88AWDL::unicast(_localAddress)) return;
    RTW88AWDL::Action initial;
    initial.awPeriod=16;initial.afPeriod=110;initial.commonLength=16;initial.presence=4;
    buildLocalDiscoverySequence(initial.sequence, (uint8_t)_masterChannel);
    const uint8_t social = initial.sequence.channel[0] ? initial.sequence.channel[0] : chooseSocialChannel((uint16_t)_masterChannel);
    if (!social) return;
    _discoveryChannel = social;
    _discoverySocialIndex = socialIndex(social) >= 0 ? (uint8_t)socialIndex(social) : 0;
    _nextSocialSweepUS = 0;
    memcpy(initial.master,_localAddress,6);memcpy(initial.syncAddress,_localAddress,6);
    initial.masterMetric=60;
    uint8_t frame[RTW88AWDL::NativeFrameSize];
    const size_t length=RTW88AWDL::buildNativeAction(frame,sizeof(frame),_localAddress,initial,0);
    if (length && setSyncFrameTemplate(frame,(uint32_t)length,false)==kIOReturnSuccess) {
        _nextPSFUS=0; _lastMIFEAW=0; _lastMIFEAWValid=false;
        publishStats();
    }
}

void RTW88AWDLManager::noteDataRX(uint32_t result)
{
    awdlGated<void>(_workLoop,_owner,[&]() -> void {
        ++_dataRx;_lastDataRxResult=result;
        /* A received AWDL data frame is evidence that the peer is on this
         * rendezvous right now. Keep the single PHY on AWDL briefly so the
         * host TCP stack can immediately answer (ACK/TLS) instead of hopping
         * back to the infrastructure AP between request and response. */
        const uint64_t now = nowUS();
        const uint64_t hold = now + 32000ULL;
        if (hold > _awdlHoldUntilUS) _awdlHoldUntilUS = hold;
        ++_activeEAWRxHolds;
        arm(1);
    });
}

void RTW88AWDLManager::flushActions()
{
    for (auto &entry : _pendingActions) {
        if (entry.packet) { mbuf_freem(entry.packet); ++_appleActionDropped; }
        entry.packet = nullptr; entry.queuedUS = 0;
    }
    _actionQueueHead = _actionQueueCount = 0;
}

bool RTW88AWDLManager::enqueueActionFrame(mbuf_t m)
{
    return awdlGated<bool>(_workLoop, _owner, [&]() -> bool {
        if (!m) return false;
        const size_t len = mbuf_pkthdr_len(m);
        uint8_t fc[2] = {};
        const bool management = len >= 24 && len <= RTW88AWDL::MaxFrame &&
            mbuf_copydata(m, 0, sizeof(fc), fc) == 0 && ((fc[0] & 0x0c) == 0);
        if (!_syncEnabled || !_awdlInterface || !management || _actionQueueCount == 32) {
            mbuf_freem(m); ++_appleActionDropped;
            publishStats();
            return false;
        }

        /* Some Ventura paths deliver the concrete Apple AWDL action through
         * BPF instead of (or before) AWDL_SYNC_FRAME_TEMPLATE. If it parses as
         * an AWDL action, adopt it as the authoritative Apple template so its
         * own channel sequence/timing drives the Realtek timeslicer. */
        if ((!_airTemplate || _nativeSchedule) && _txBuffer &&
            mbuf_copydata(m, 0, len, _txBuffer) == 0) {
            RTW88AWDL::Action appleAction;
            if (RTW88AWDL::parseAction(_txBuffer, (uint32_t)len, appleAction) &&
                setSyncFrameTemplate(_txBuffer, (uint32_t)len, true) == kIOReturnSuccess)
                ++_bpfTemplateAdoptions;
        }

        const uint64_t queuedAt = nowUS();
        if (!_airTemplate && (!_fallbackDeadlineUS || _fallbackDeadlineUS > queuedAt + 100000ULL))
            _fallbackDeadlineUS = queuedAt + 100000ULL;
        PendingAction &entry = _pendingActions[(_actionQueueHead + _actionQueueCount) % 32];
        entry.packet = m; entry.queuedUS = queuedAt;
        ++_actionQueueCount; ++_appleActionQueued;
        arm(1);
        return true;
    });
}

void RTW88AWDLManager::drainActions(uint64_t now)
{
    unsigned budget = 1; // one management submission per timer visit
    while (_actionQueueCount && budget--) {
        PendingAction entry = _pendingActions[_actionQueueHead];
        _pendingActions[_actionQueueHead] = {};
        _actionQueueHead = uint8_t((_actionQueueHead + 1) % 32);
        --_actionQueueCount;
        const size_t len = entry.packet ? mbuf_pkthdr_len(entry.packet) : 0;
        const bool stale = !entry.packet || now < entry.queuedUS || now - entry.queuedUS > 750000ULL;
        if (stale || len < 24 || len > RTW88AWDL::MaxFrame ||
            mbuf_copydata(entry.packet, 0, len, _txBuffer) != 0) {
            if (entry.packet) mbuf_freem(entry.packet);
            ++_appleActionDropped;
            continue;
        }
        /* BPF can enqueue an Apple-generated AWDL action several hundred
         * milliseconds before the single PHY gets an AWDL window. Its timing
         * fields are then stale. When IO80211 owns the schedule, re-stamp only
         * those parsed actions that match the authoritative Apple schedule;
         * never reinterpret them using the native fallback schedule. */
        if (!_nativeSchedule) {
            RTW88AWDL::Action queuedAction;
            if (RTW88AWDL::parseAction(_txBuffer, len, queuedAction) && queuedAction.actionOffset == 24) {
                if (queuedAction.awPeriod != _action.awPeriod || queuedAction.presence != _action.presence ||
                    memcmp(queuedAction.sequence.channel, _action.sequence.channel, 16)) {
                    mbuf_freem(entry.packet); ++_appleActionDropped;
                    continue; // superseded control frame must not advertise an old schedule
                }
                memcpy(_txBuffer + 10, _localAddress, 6);
                const auto sendWindow = RTW88AWDL::window(_clock, _action.sequence, now);
                if (sendWindow.channel) {
                    RTW88AWDL::stamp(_txBuffer, queuedAction, sendWindow, now, _actionSequence++);
                    ++_appleActionRestamped;
                }
            }
        }
        if (_backend->txRawManagementFrame(_txBuffer, (uint32_t)len)) {
            ++_appleActionTx; ++_actionTx;
        } else {
            ++_appleActionDropped;
        }
        mbuf_freem(entry.packet);
    }
}

void RTW88AWDLManager::flushData()
{
    for (auto &entry : _pending) {
        if (entry.packet) { mbuf_freem(entry.packet); ++_dataDropped; }
        entry.packet = nullptr; entry.queuedUS = 0;
    }
    _queueHead = _queueCount = 0;
}

bool RTW88AWDLManager::enqueueData(mbuf_t m)
{
    return awdlGated<bool>(_workLoop, _owner, [&]() -> bool {
    ++_dataEnqueueAttempts;
    if (!m) return false;
    const size_t length = mbuf_pkthdr_len(m);
    if (!_syncEnabled || !_awdlInterface || !_airTemplate) {
        mbuf_freem(m); ++_dataDropped; ++_dataDropNotReady;
        publishStats();
        return false;
    }
    if (length < 14 || length > 4096) {
        mbuf_freem(m); ++_dataDropped; ++_dataDropBadLength;
        publishStats();
        return false;
    }
    if (_queueCount == 128) {
        mbuf_freem(m); ++_dataDropped; ++_dataDropQueueFull;
        publishStats();
        return false;
    }
    Pending &entry = _pending[(_queueHead + _queueCount) % 128];
    entry.packet = m; entry.queuedUS = nowUS();
    ++_queueCount; ++_dataEnqueued;
    arm(1);
    return true;
    });
}

bool RTW88AWDLManager::observeAction(const uint8_t *frame, uint32_t length, int8_t rssi,
                                      uint16_t channel, uint32_t rxTsfLow, bool rxTsfValid,
                                      PeerEvent *event)
{
    return awdlGated<bool>(_workLoop, _owner, [&]() -> bool {
    if (event) *event = PeerEvent();
    if (!frame || length < 40) return false;
    if (!_awdlInterface || !memcmp(frame + 10, _localAddress, 6)) return false;
    ++_actionCandidates;
    const uint64_t now = nowUS();
    const uint64_t rxHostUS = hostTimeForRxTSF(rxTsfLow, rxTsfValid, now);
    RTW88AWDL::Action action;
    RTW88AWDL::ParseFailure failure;
    if (!RTW88AWDL::parseAction(frame, length, action, &failure) || action.actionOffset != 24) {
        ++_actionParseRejected;
        // One bounded management-frame sample per second, never data traffic.
        // Preserve the bytes rather than guessing which Apple TLV differed.
        if (_owner && length <= RTW88AWDL::MaxFrame &&
            (_actionParseRejected == 1 || now - _lastRejectReportUS >= 1000000)) {
            _owner->setProperty("AWDL_REJECT_REASON", failure.reason);
            _owner->setProperty("AWDL_REJECT_OFFSET", (uint64_t)failure.offset, 32);
            // IORegistry's legacy byte-copy overload lacks const qualification.
            _owner->setProperty("AWDL_REJECT_FRAME", const_cast<uint8_t *>(frame), length);
            _lastRejectReportUS = now;
        }
        return false;
    }
    RTW88AWDL::Clock clock;
    if (!clock.set(action, rxHostUS)) { ++_actionClockRejected; return false; }
    if (action.electionValid && memcmp(action.master, action.syncMaster, 6))
        ++_electionSyncMasterDifferences;
    Peer *peer = nullptr, *freeSlot = nullptr, *expiredSlot = nullptr;
    uint64_t oldestExpired = UINT64_MAX;
    for (auto &p : _peers) {
        if (p.seenUS && !memcmp(p.mac, frame + 10, 6)) { peer = &p; break; }
        if (!p.seenUS && !freeSlot) freeSlot = &p;
        /* Never overwrite a live or published peer just because it happens
         * to be the oldest array entry. That inherited sawMIF/version/valid
         * state and could publish an unrelated MAC as already validated.
         * Reuse only an expired slot that is no longer published. */
        if (p.seenUS && !p.announced && now >= p.seenUS &&
            now - p.seenUS > 3000000ULL && p.seenUS < oldestExpired) {
            expiredSlot = &p;
            oldestExpired = p.seenUS;
        }
    }
    if (!peer) {
        peer = freeSlot ? freeSlot : expiredSlot;
        if (!peer) { ++_peerTableDrops; return false; }
        *peer = Peer();
        ++_peerSlotResets;
    }
    memcpy(peer->mac, frame + 10, 6);
    peer->clock = clock; peer->sequence = action.sequence; peer->seenUS = now;
    peer->timing = action;
    if (action.electionValid) peer->election = action;
    peer->lastRSSI = rssi; peer->lastChannel = channel; peer->lastSubtype = action.subtype;
    // Retain partial advertisements for promotion; elect only valid peers.
    if (action.subtype == 3) {
        if (!peer->sawMIF) ++_mifPeersObserved;
        peer->sawMIF = true;
        ++_mifRx;
    }
    if (action.versionValid) {
        if (!peer->versionValid) ++_versionPeersObserved;
        peer->versionValid = true; peer->version = action.version;
        peer->deviceClass = action.deviceClass;
        ++_versionRx;
    }
    // OWL promotes peers after MIF + version/device class, before election.
    peer->valid = peer->sawMIF && peer->versionValid &&
                  peer->version != 0 && peer->deviceClass != 0;
    _lastActionRxUS = now;
    if (isConcreteChannel(action.masterChannel))
        _observedMasterChannel = action.masterChannel;
    if (isConcreteChannel(action.nextAwChannel))
        _nextAWChannel = action.nextAwChannel;
    ++_actionRx;
    if (_nativeSchedule) electNativePeer(now);
    // IO80211 owns election. Synchronization is against the immediate sync peer
    // advertised in election-v2, not necessarily the elected top master.  In a
    // multi-hop AWDL tree master_addr and sync_addr legitimately differ.
    if (!_nativeSchedule && _airTemplate && !memcmp(_action.syncAddress, frame + 10, 6) &&
        action.awPeriod == _action.awPeriod && action.presence == _action.presence) {
        _clock = clock;
        ++_syncUpdates;
    }
    if (peer->valid && event) {
        /* The stable Realtek-AirPort-Family baseline publishes a validated
         * AWDL peer to IO80211 on promotion and then at most once per second.
         * Keep that proven lifecycle while leaving the radio/datapath fully
         * isolated from peer publication.  The private method return value is
         * deliberately not used as an IOReturn by the caller. */
        event->publish = !peer->announced || !peer->lastPresenceUS ||
                         now < peer->lastPresenceUS ||
                         now - peer->lastPresenceUS >= 1000000ULL;
        memcpy(event->mac, peer->mac, sizeof(event->mac));
        event->rssi = peer->lastRSSI;
        event->channel = peer->lastChannel;
        event->subtype = peer->lastSubtype;
        event->ipv6[0] = 0xfe; event->ipv6[1] = 0x80;
        event->ipv6[8]  = peer->mac[0] ^ 0x02;
        event->ipv6[9]  = peer->mac[1];
        event->ipv6[10] = peer->mac[2];
        event->ipv6[11] = 0xff; event->ipv6[12] = 0xfe;
        event->ipv6[13] = peer->mac[3]; event->ipv6[14] = peer->mac[4];
        event->ipv6[15] = peer->mac[5];
        if (event->publish) {
            peer->announced = true;
            peer->lastPresenceUS = now;
        }
    }
    return peer->valid;
    });
}

bool RTW88AWDLManager::peerRadioMetadata(const uint8_t *mac, int8_t *rssi,
                                             uint16_t *channel, uint8_t *subtype)
{
    if (!mac) return false;
    return awdlGated<bool>(_workLoop, _owner, [&]() -> bool {
        for (const auto &peer : _peers) {
            if (!peer.seenUS || memcmp(peer.mac, mac, 6)) continue;
            if (rssi) *rssi = peer.lastRSSI;
            if (channel) *channel = peer.lastChannel;
            if (subtype) *subtype = peer.lastSubtype;
            return true;
        }
        return false;
    });
}

void RTW88AWDLManager::confirmPeerPresence(const uint8_t *mac, bool accepted)
{
    if (!mac) return;
    awdlGated<void>(_workLoop, _owner, [&]() -> void {
        for (auto &peer : _peers) {
            if (!peer.seenUS || memcmp(peer.mac, mac, 6)) continue;
            if (accepted) {
                peer.announced = true;
                peer.lastPresenceUS = nowUS();
                ++_peerPublishAccepted;
            } else {
                /* A failed refresh must not erase an already-published peer:
                 * IO80211 may still own that peer object.  New peers remain
                 * unannounced naturally, while both paths are retryable. */
                ++_peerPublishFailed;
            }
            publishStats();
            break;
        }
    });
}

uint32_t RTW88AWDLManager::expirePublishedPeers(uint8_t *outMacs, uint32_t capacity)
{
    return awdlGated<uint32_t>(_workLoop, _owner, [&]() -> uint32_t {
        if (!outMacs || !capacity) return 0;
        const uint64_t now = nowUS();
        uint32_t count = 0;
        for (auto &peer : _peers) {
            if (!peer.announced || !peer.seenUS || now < peer.seenUS ||
                now - peer.seenUS <= 3000000ULL)
                continue;
            if (count >= capacity)
                continue; /* leave it announced so the next timer can retire it */
            memcpy(outMacs + count * 6, peer.mac, 6);
            ++count;
            /* Do not leave stale peer state in IO80211. A future MIF/version
             * observation will promote this MAC again and generate a fresh
             * presence event. */
            peer.announced = false;
            peer.lastPresenceUS = 0;
            peer.lastPresenceAttemptUS = 0;
            peer.valid = false;
            peer.sawMIF = false;
            peer.versionValid = false;
            peer.version = 0;
            peer.deviceClass = 0;
        }
        return count;
    });
}

void RTW88AWDLManager::drainData(uint64_t now, const RTW88AWDL::Window &window)
{
    const unsigned count = _queueCount;
    unsigned submitted = 0;
    for (unsigned i = 0; i < count; ++i) {
        Pending entry = _pending[_queueHead];
        _pending[_queueHead] = {};
        _queueHead = (_queueHead + 1) % 128;
        --_queueCount;
        uint8_t destination[6] = {};
        /* The TCP stack starts retransmitting long before the old 2-3 second
         * link-layer lifetime. Keeping those stale copies in the AWDL queue
         * caused a later availability window to dump old SYN/ACK/TLS frames
         * together with their retransmissions. One complete 16-EAW cycle is
         * about one second with the common 16 TU / presence=4 schedule, so
         * 1.2 s still gives a sparse peer rendezvous a fair chance without
         * building a multi-second backlog. */
        const bool expired = !entry.packet || now < entry.queuedUS ||
                             now - entry.queuedUS > 1200000ULL;
        if (expired || mbuf_copydata(entry.packet, 0, 6, destination) != 0) {
            if (entry.packet) mbuf_freem(entry.packet);
            ++_dataDropped; ++_dataDropExpired;
            continue;
        }

        bool ready = false;
        const bool multicast = (destination[0] & 1U) != 0;
        if (multicast) {
            /* OWL schedules multicast in EAW slots 0 and 10. Keep multicast
             * deterministic instead of spraying mDNS in arbitrary same-channel
             * peer windows: Apple peers may be on that channel but not in the
             * multicast receive phase. The 1.2 s queue lifetime spans a full
             * 16-EAW cycle at the normal 16 TU/presence=4 cadence. */
            if (RTW88AWDL::multicastWindow(window) && RTW88AWDL::insideGuard(window)) {
                ready = true;
                ++_dataMulticastFallbackWindow;
            } else {
                ++_dataDeferredMulticastWindow;
            }
        } else {
            bool matchedPeer = false;
            for (const auto &peer : _peers) {
                if (!peer.valid || !peer.seenUS || now < peer.seenUS ||
                    now - peer.seenUS > 3000000ULL || memcmp(destination, peer.mac, 6)) continue;
                matchedPeer = true;
                const auto pw = RTW88AWDL::window(peer.clock, peer.sequence, now);
                ready = pw.channel == window.channel && RTW88AWDL::insideGuard(pw);
                if (!ready) ++_dataDeferredPeerWindow;
                break;
            }
            if (!matchedPeer) ++_dataDeferredNoPeer;
        }

        if (ready && submitted < 1) {
            if (_backend->canTransmitAWDL()) {
                ++_dataTxAttempts;
                if (_backend->txAWDLDataFrame(entry.packet)) {
                    ++_dataTx;
                    /* Keep the radio through the remainder of this EAW (less
                     * the guard) after a successful data submission. This is
                     * crucial for TCP: the peer's ACK/response normally lands
                     * after our queue has become empty. */
                    const uint64_t guardUS = 3ULL * 1024ULL;
                    uint64_t dwell = window.remainingUS > guardUS ?
                                     window.remainingUS - guardUS : 12000ULL;
                    if (dwell < 12000ULL) dwell = 12000ULL;
                    if (dwell > 60000ULL) dwell = 60000ULL;
                    const uint64_t hold = now + dwell;
                    if (hold > _awdlHoldUntilUS) _awdlHoldUntilUS = hold;
                    ++_activeEAWTxHolds;
                } else { ++_dataDropped; ++_dataTxHwFailed; }
                ++submitted;
                continue;
            }
            ++_dataDeferredRadioBusy;
        } else if (ready) {
            /* rtw88 PCI TX is asynchronous: txAWDLDataFrame() only places the
             * skb into the DMA ring and kicks the queue. At our conservative
             * 6 Mbps AWDL rate, a full-size frame consumes roughly a few ms of
             * air time including 802.11 overhead/ACK. Queuing a burst of up to
             * 16 frames inside a ~16 TU common window lets descriptors survive
             * past the channel hop back to the infrastructure AP. OWL sends a
             * single unicast packet per eligible scheduling callback; mirror
             * that pacing here and revisit the queue on the next 4 ms tick. */
            ++_dataTxPacedDefers;
        }

        _pending[(_queueHead + _queueCount) % 128] = entry;
        ++_queueCount;
    }
}

void RTW88AWDLManager::publishStats()
{
    if (!_owner) return;
    const char *plane = !_awdlInterface ? "no-interface" :
        !_syncEnabled ? "sync-disabled" :
        !_airTemplate ? "waiting-io80211" :
        !_nativeSchedule ? "io80211-template" :
        (_appleControlMask & ~kAppleCtlVIF) ? "hybrid-bootstrap" : "driver-bootstrap";
    _backend->publishTxReportDiagnostics(_owner);
    _owner->setProperty("AWDL_SCHEDULER_STATE", plane);
    _owner->setProperty("AWDL_CONTROL_PLANE", plane);
    _owner->setProperty("AWDL_SCHEDULER_VERSION", "2.0.1-discovery-rx-v16");
    _owner->setProperty("AWDL_PEER_PUBLICATION_MODE", "stable-direct-presence");
    _owner->setProperty("AWDL_OPENAWDL_ALIGNMENT", "opclass-mif-ht-election-restamp");
    _owner->setProperty("AWDL_RADIO_BACKEND", "rtw88-pcie");
    _owner->setProperty("AWDL_RADIO_CAPS", (uint64_t)0, 32);
    _owner->setProperty("AWDL_APPLE_CONTROL_MASK", (uint64_t)_appleControlMask, 32);
    _owner->setProperty("AWDL_IO80211_CONTROL_SEEN", (uint64_t)((_appleControlMask & ~kAppleCtlVIF) != 0), 8);
    _owner->setProperty("AWDL_ACTION_CANDIDATES", (uint64_t)_actionCandidates, 32);
    _owner->setProperty("AWDL_ACTION_PARSE_REJECTED", (uint64_t)_actionParseRejected, 32);
    _owner->setProperty("AWDL_ELECTION_SYNC_MASTER_DIFFERENCES", (uint64_t)_electionSyncMasterDifferences, 32);
    _owner->setProperty("AWDL_ACTION_CLOCK_REJECTED", (uint64_t)_actionClockRejected, 32);
    _owner->setProperty("AWDL_CONTROL_COMMIT", "complete-action-template");
    _owner->setProperty("AWDL_TEMPLATE_SOURCE",_nativeSchedule ? "driver" : "IO80211");
    _owner->setProperty("AWDL_DATA_RX",(uint64_t)_dataRx,32);
    _owner->setProperty("AWDL_DATA_RX_RAW_RETURN",(uint64_t)_lastDataRxResult,32);
    _owner->setProperty("AWDL_ELECTION_HEIGHT",(uint64_t)_action.height,32);
    _owner->setProperty("AWDL_ACTION_TX", (uint64_t)_actionTx, 32);
    _owner->setProperty("AWDL_APPLE_AF_QUEUED", (uint64_t)_appleActionQueued, 32);
    _owner->setProperty("AWDL_APPLE_AF_TX", (uint64_t)_appleActionTx, 32);
    _owner->setProperty("AWDL_APPLE_AF_DROPPED", (uint64_t)_appleActionDropped, 32);
    _owner->setProperty("AWDL_APPLE_AF_RESTAMPED", (uint64_t)_appleActionRestamped, 32);
    _owner->setProperty("AWDL_APPLE_AF_QUEUE_DEPTH", (uint64_t)_actionQueueCount, 32);
    _owner->setProperty("AWDL_BPF_TEMPLATE_ADOPTED", (uint64_t)_bpfTemplateAdoptions, 32);
    _owner->setProperty("AWDL_PSF_TX", (uint64_t)_psfTx, 32);
    _owner->setProperty("AWDL_MIF_TX", (uint64_t)_mifTx, 32);
    uint32_t validPeers = 0, observedPeers = 0, mifPeers = 0, versionPeers = 0;
    uint8_t validPeerMACs[32 * 6] = {};
    const uint64_t peerNow = nowUS();
    for (const auto &peer : _peers) {
        if (!peer.seenUS || peerNow < peer.seenUS || peerNow - peer.seenUS > 3000000)
            continue;
        ++observedPeers;
        if (peer.sawMIF) ++mifPeers;
        if (peer.versionValid) ++versionPeers;
        if (peer.valid) {
            memcpy(validPeerMACs + validPeers * 6, peer.mac, 6);
            ++validPeers;
        }
    }
    _owner->setProperty("AWDL_OBSERVED_PEERS", (uint64_t)observedPeers, 32);
    _owner->setProperty("AWDL_MIF_PEERS", (uint64_t)mifPeers, 32);
    _owner->setProperty("AWDL_VERSION_PEERS", (uint64_t)versionPeers, 32);
    _owner->setProperty("AWDL_VALID_PEERS", (uint64_t)validPeers, 32);
    _owner->setProperty("AWDL_VALID_PEER_MACS", validPeerMACs, validPeers * 6);
    const char *phase = !_awdlInterface ? "down" : !_syncEnabled ? "disabled" :
        !_airTemplate ? "awaiting-control" : !validPeers ? "discovery" :
        (_peerRegistrations || _dataRx || _dataTx) ? "data-path" : "synchronized";
    _owner->setProperty("AWDL_PHASE", phase);
    _owner->setProperty("AWDL_PEER_PUBLISH_ACCEPTED", (uint64_t)_peerPublishAccepted, 32);
    _owner->setProperty("AWDL_PEER_PUBLISH_FAILED", (uint64_t)_peerPublishFailed, 32);
    _owner->setProperty("AWDL_PEER_PUBLISH_RETRIES", (uint64_t)_peerPublishRetries, 32);
    _owner->setProperty("AWDL_PEER_TRAFFIC_REGISTRATIONS", (uint64_t)_peerRegistrations, 32);
    _owner->setProperty("AWDL_MIF_RX", (uint64_t)_mifRx, 32);
    _owner->setProperty("AWDL_VERSION_RX", (uint64_t)_versionRx, 32);
    _owner->setProperty("AWDL_MIF_PEERS_EVER", (uint64_t)_mifPeersObserved, 32);
    _owner->setProperty("AWDL_VERSION_PEERS_EVER", (uint64_t)_versionPeersObserved, 32);
    _owner->setProperty("AWDL_ACTION_RX", (uint64_t)_actionRx, 32);
    _owner->setProperty("AWDL_RX_TSF_USED", _rxTSFOffsetValid ? kOSBooleanTrue : kOSBooleanFalse);
    _owner->setProperty("AWDL_RX_TSF_SAMPLES", (uint64_t)_rxTSFSamples, 32);
    _owner->setProperty("AWDL_RX_TSF_RESETS", (uint64_t)_rxTSFResets, 32);
    _owner->setProperty("AWDL_RX_TSF_LAST_LOW", (uint64_t)_rxTSFLastLow, 32);
    _owner->setProperty("AWDL_RX_TSF_LAST_EXTENDED", (uint64_t)_rxTSFLastExtended, 64);
    _owner->setProperty("AWDL_RX_TSF_HOSTSTAMP_US", (uint64_t)_rxTSFLastHostStampUS, 64);
    _owner->setProperty("AWDL_RX_TSF_DELAY_US", (uint64_t)_rxTSFLastDelayUS, 32);
    _owner->setProperty("AWDL_SYNC_UPDATES", (uint64_t)_syncUpdates, 32);
    _owner->setProperty("AWDL_DATA_TX", (uint64_t)_dataTx, 32);
    _owner->setProperty("AWDL_DATA_TX_ATTEMPTS", (uint64_t)_dataTxAttempts, 32);
    _owner->setProperty("AWDL_DATA_TX_HW_FAILED", (uint64_t)_dataTxHwFailed, 32);
    if (_backend) {
        _owner->setProperty("AWDL_RX_HW_PORT", (uint64_t)(uint32_t)_backend->awdlRXPort(), 32);
        _owner->setProperty("AWDL_RX_HW_PORT_RESULT", (uint64_t)(uint32_t)_backend->awdlRXPortResult(), 32);
        _owner->setProperty("AWDL_RX_HW_PORT_PROGRAMMED", _backend->awdlRXPort() >= 0 ? kOSBooleanTrue : kOSBooleanFalse);
        const uint32_t requested = _backend->awdlTxStatusRequested();
        const uint32_t completed = _backend->awdlTxStatusCompleted();
        const uint32_t outstanding = _backend->awdlTxStatusPending();
        uint8_t lastDst[6] = {};
        _backend->copyAWDLTxLastDestination(lastDst);
        _owner->setProperty("AWDL_TX_UNICAST_SUBMITTED", (uint64_t)_backend->awdlTxUnicastSubmitted(), 32);
        _owner->setProperty("AWDL_TX_MULTICAST_SUBMITTED", (uint64_t)_backend->awdlTxMulticastSubmitted(), 32);
        _owner->setProperty("AWDL_TX_STATUS_REQUESTED", (uint64_t)requested, 32);
        _owner->setProperty("AWDL_TX_STATUS_COMPLETED", (uint64_t)completed, 32);
        _owner->setProperty("AWDL_TX_STATUS_ACKED", (uint64_t)_backend->awdlTxStatusAcked(), 32);
        _owner->setProperty("AWDL_TX_STATUS_NOACK", (uint64_t)_backend->awdlTxStatusNoAck(), 32);
        _owner->setProperty("AWDL_TX_STATUS_OUTSTANDING", (uint64_t)outstanding, 32);
        _owner->setProperty("AWDL_TX_STATUS_LAST_DST", lastDst, sizeof(lastDst));
        _owner->setProperty("AWDL_TX_STATUS_LAST_ACKED", _backend->awdlTxLastAcked() ? kOSBooleanTrue : kOSBooleanFalse);
    }
    _owner->setProperty("AWDL_DATA_TX_PACE_LIMIT", (uint64_t)1, 32);
    _owner->setProperty("AWDL_DATA_TX_PACED_DEFERS", (uint64_t)_dataTxPacedDefers, 32);
    const bool peerAvailability = validPeers != 0 && _syncPeerSequenceActive;
    const bool activeEAW = peerAvailability || _queueCount || _peerRegistrations ||
                           (peerNow < _awdlHoldUntilUS);
    _owner->setProperty("AWDL_ACTIVE_EAW_MODE", activeEAW ? kOSBooleanTrue : kOSBooleanFalse);
    _owner->setProperty("AWDL_ACTIVE_EAW_REASON",
                        peerAvailability ? "peer-sequence" :
                        (_queueCount ? "queued-data" :
                         (_peerRegistrations ? "io80211-registration" :
                          ((peerNow < _awdlHoldUntilUS) ? "tx-rx-hold" : "idle"))));
    _owner->setProperty("AWDL_VALID_PEER_FULL_EAW", validPeers ? kOSBooleanTrue : kOSBooleanFalse);
    _owner->setProperty("AWDL_ADVERTISED_EAW_RX", kOSBooleanTrue);
    _owner->setProperty("AWDL_NULL_SLOT_STA_RESTORES", (uint64_t)_nullSlotStaRestores, 32);
    _owner->setProperty("AWDL_ACTIVE_EAW_VISITS", (uint64_t)_activeEAWVisits, 32);
    _owner->setProperty("AWDL_ACTIVE_EAW_TX_HOLDS", (uint64_t)_activeEAWTxHolds, 32);
    _owner->setProperty("AWDL_ACTIVE_EAW_RX_HOLDS", (uint64_t)_activeEAWRxHolds, 32);
    _owner->setProperty("AWDL_PEER_SLOT_RESETS", (uint64_t)_peerSlotResets, 32);
    _owner->setProperty("AWDL_PEER_TABLE_DROPS", (uint64_t)_peerTableDrops, 32);
    _owner->setProperty("AWDL_DATA_QUEUE_MAX_AGE_US", (uint64_t)1200000, 32);
    _owner->setProperty("AWDL_DATA_ENQUEUE_ATTEMPTS", (uint64_t)_dataEnqueueAttempts, 32);
    _owner->setProperty("AWDL_DATA_ENQUEUED", (uint64_t)_dataEnqueued, 32);
    _owner->setProperty("AWDL_DATA_DROPPED", (uint64_t)_dataDropped, 32);
    _owner->setProperty("AWDL_DATA_DROP_NOT_READY", (uint64_t)_dataDropNotReady, 32);
    _owner->setProperty("AWDL_DATA_DROP_BAD_LENGTH", (uint64_t)_dataDropBadLength, 32);
    _owner->setProperty("AWDL_DATA_DROP_QUEUE_FULL", (uint64_t)_dataDropQueueFull, 32);
    _owner->setProperty("AWDL_DATA_DROP_EXPIRED", (uint64_t)_dataDropExpired, 32);
    _owner->setProperty("AWDL_DATA_DEFER_NO_PEER", (uint64_t)_dataDeferredNoPeer, 32);
    _owner->setProperty("AWDL_DATA_DEFER_PEER_WINDOW", (uint64_t)_dataDeferredPeerWindow, 32);
    _owner->setProperty("AWDL_DATA_DEFER_MULTICAST_WINDOW", (uint64_t)_dataDeferredMulticastWindow, 32);
    _owner->setProperty("AWDL_DATA_DEFER_RADIO_BUSY", (uint64_t)_dataDeferredRadioBusy, 32);
    _owner->setProperty("AWDL_DATA_MULTICAST_PEER_WINDOW", (uint64_t)_dataMulticastPeerWindow, 32);
    _owner->setProperty("AWDL_DATA_MULTICAST_FALLBACK_WINDOW", (uint64_t)_dataMulticastFallbackWindow, 32);
    _owner->setProperty("AWDL_QUEUE_DEPTH", (uint64_t)_queueCount, 32);
    _owner->setProperty("AWDL_BLOCKED_WINDOWS", (uint64_t)_blockedWindows, 32);
    _owner->setProperty("AWDL_WINDOW_SKIPS", (uint64_t)_windowSkips, 32);
    _owner->setProperty("AWDL_DISCOVERY_CHANNEL", (uint64_t)_discoveryChannel, 32);
    _owner->setProperty("AWDL_SOCIAL_SWEEPS", (uint64_t)_socialSweeps, 32);
    _owner->setProperty("AWDL_SYNC_PEER_SEQUENCE_ACTIVE",
                        _syncPeerSequenceActive ? kOSBooleanTrue : kOSBooleanFalse);
    _owner->setProperty("AWDL_SYNC_PEER_SEQUENCE_ADOPTIONS",
                        (uint64_t)_syncPeerSequenceAdoptions, 32);
    if (_syncPeerSequenceActive) {
        _owner->setProperty("AWDL_SYNC_PEER_MAC", _syncPeerMac, sizeof(_syncPeerMac));
        _owner->setProperty("AWDL_SYNC_PEER_SEQUENCE", _action.sequence.channel,
                            sizeof(_action.sequence.channel));
    }
    const auto telemetryWindow = RTW88AWDL::window(_clock, _action.sequence, peerNow);
    _owner->setProperty("AWDL_SCHEDULER_CHANNEL", (uint64_t)telemetryWindow.channel, 32);
    _owner->setProperty("AWDL_SCHEDULER_SLOT", (uint64_t)telemetryWindow.slot, 32);
    _owner->setProperty("AWDL_MASTER_CHANNEL_RAW", (uint64_t)_masterChannelRaw, 32);
    _owner->setProperty("AWDL_MASTER_CHANNEL_HINT", (uint64_t)_masterChannel, 32);
    _owner->setProperty("AWDL_OBSERVED_MASTER_CHANNEL", (uint64_t)_observedMasterChannel, 32);
    _owner->setProperty("AWDL_NEXT_AW_CHANNEL", (uint64_t)_nextAWChannel, 32);
    _owner->setProperty("AWDL_REPORTED_CHANNEL", (uint64_t)reportedChannel(), 32);
    _owner->setProperty("AWDL_CHANNEL_RESULT", (uint64_t)(uint32_t)_lastChannelResult, 32);
}

void RTW88AWDLManager::electNativePeer(uint64_t now)
{
    Peer *best = nullptr;
    uint32_t counter = 0, metric = 60, height = 0;
    const uint8_t *address = _localAddress;
    for (auto &peer : _peers) {
        const auto &e = peer.election;
        if (!peer.valid || !peer.seenUS || now < peer.seenUS ||
            now - peer.seenUS > 3000000 || !e.electionValid || e.height >= 10 ||
            !memcmp(e.master, _localAddress, 6) || !memcmp(e.syncAddress, _localAddress, 6)) continue;
        bool usable = peer.sequence.count == 16 && peer.sequence.stride == peer.clock.presence;
        bool concrete = false;
        for (uint8_t channel : peer.sequence.channel) {
            if (!channel) continue;
            concrete = true;
            if (!_backend->supportsAWDLChannel(channel)) usable = false;
        }
        if (!usable || !concrete) continue;
        const bool better = e.masterCounter > counter ||
            (e.masterCounter == counter && (e.masterMetric > metric ||
             (e.masterMetric == metric && (e.height < height ||
              (e.height == height && memcmp(peer.mac, address, 6) > 0)))));
        if (!better) continue;
        best = &peer; counter = e.masterCounter; metric = e.masterMetric;
        height = e.height; address = peer.mac;
    }
    if (!best) {
        // Let the common expiry path restore the complete bootstrap schedule.
        if (_syncPeerSequenceActive && now > 3000001) _masterSeenUS = now - 3000001;
        return;
    }
    const bool changed = !_syncPeerSequenceActive || memcmp(_syncPeerMac, best->mac, 6) ||
        memcmp(_action.sequence.channel, best->sequence.channel, 16) ||
        _action.presence != best->clock.presence || _action.awPeriod != best->clock.periodTU;
    if (_masterSeenUS != best->seenUS || changed) ++_syncUpdates;
    _clock = best->clock;
    _action.sequence = best->sequence;
    _action.awPeriod = best->clock.periodTU; _action.presence = best->clock.presence;
    _action.commonLength = best->timing.commonLength;
    memcpy(_action.master, best->election.master, 6);
    memcpy(_action.syncAddress, best->mac, 6);
    _action.masterCounter = counter; _action.masterMetric = metric; _action.height = height + 1;
    memcpy(_syncPeerMac, best->mac, 6); _syncPeerSequenceActive = true;
    _masterSeenUS = best->seenUS;
    if (changed) {
        ++_syncPeerSequenceAdoptions;
        _lastMIFEAWValid = false; _nextPSFUS = 0;
    }
}

bool RTW88AWDLManager::tick()
{
    return awdlGated<bool>(_workLoop, _owner, [&]() -> bool {
    if (_radioSuspended || !(_backend != nullptr) || !_syncEnabled || !_awdlInterface || !_txBuffer) return false;
    uint64_t now = nowUS();
    if (!_airTemplate) {
        if (!_fallbackDeadlineUS) _fallbackDeadlineUS = now + 1500000ULL;
        if (now >= _fallbackDeadlineUS) bootstrapNative();
        if (!_airTemplate) {
            if (now >= _lastStatsUS + 250000ULL) { publishStats(); _lastStatsUS = now; }
            arm(25);
            return false;
        }
        now = nowUS();
    }
    if (_nativeSchedule) electNativePeer(now);
    if (_nativeSchedule && _masterSeenUS && now-_masterSeenUS>3000000) {
        memcpy(_action.master,_localAddress,6);memcpy(_action.syncAddress,_localAddress,6);
        _action.height=0;_action.masterCounter=0;_action.masterMetric=60;
        _action.awPeriod=16;_action.presence=4;_action.commonLength=16;
        _syncPeerSequenceActive = false;
        bzero(_syncPeerMac, sizeof(_syncPeerMac));
        buildLocalDiscoverySequence(_action.sequence, _discoveryChannel ? _discoveryChannel : (uint8_t)_masterChannel);
        const uint8_t fallbackSocial = _action.sequence.channel[0];
        if (!fallbackSocial) { arm(25); return false; }
        _discoveryChannel=fallbackSocial;
        _discoverySocialIndex=(uint8_t)socialIndex(fallbackSocial);
        _clock.epochUS=now;_clock.epochAW=0;_clock.periodTU=16;_clock.presence=4;
        _masterSeenUS=0;_nextSocialSweepUS=0;_lastMIFEAWValid=false;_nextPSFUS=0;
    }
    /* Discovery follows the complete local 16-entry sequence. Do not rewrite
     * the whole schedule every 220 ms or visit only a fraction of EAWs: that
     * optimization made discovery probabilistic before AWDL was functional. */
    const bool recentAction = _lastActionRxUS && now >= _lastActionRxUS &&
                              now - _lastActionRxUS <= 750000ULL;

    /* While native fallback has no current sync peer and no recent valid
     * Apple action, rotate the 5 GHz social channel.  Do not key this off the
     * cumulative ACTION_RX counter: once that counter became non-zero v9 would
     * never sweep again after peers expired, making later discovery dependent
     * on whichever 5 GHz social channel happened to be selected first. */
    const bool sta = _backend->staAssociatedForAWDL();
    const bool peerPresent = _syncPeerSequenceActive || recentAction;
    /* While connected, only one cycle in four listens: change the 5 GHz channel
     * at that pace, so that consecutive listening cycles alternate it. */
    const uint64_t sweepUS = sta ? RTW88AWDL::IdleDiscoveryCycles * 1048576ULL : 1000000ULL;
    if (_nativeSchedule && !peerPresent) {
        if (!_nextSocialSweepUS) {
            _nextSocialSweepUS = now + sweepUS;
        } else if (now >= _nextSocialSweepUS) {
            uint8_t next5 = 0;
            if (_discoveryChannel == 149 && _backend->supportsAWDLChannel(44))
                next5 = 44;
            else if (_discoveryChannel == 44 && _backend->supportsAWDLChannel(149))
                next5 = 149;
            else if (_backend->supportsAWDLChannel(149))
                next5 = 149;
            else if (_backend->supportsAWDLChannel(44))
                next5 = 44;
            if (next5 && next5 != _discoveryChannel) {
                _discoveryChannel = next5;
                _discoverySocialIndex = (uint8_t)socialIndex(next5);
                buildLocalDiscoverySequence(_action.sequence, next5);
                _lastMIFEAWValid = false;
                _nextPSFUS = 0;
                ++_socialSweeps;
            }
            _nextSocialSweepUS = now + sweepUS;
        }
    } else {
        _nextSocialSweepUS = 0;
    }

    /* The schedule as this radio can keep it: no channel in a cycle reserved
     * for the AP. */
    auto currentWindow = [&](uint64_t at) {
        auto w = RTW88AWDL::window(_clock, _action.sequence, at);
        if (sta && RTW88AWDL::reservedForStation(_action.sequence, w, peerPresent))
            w.channel = 0;
        return w;
    };
    auto window = currentWindow(now);

    /* Every non-null advertised EAW is a receive promise, including before
     * peer promotion and with an Apple-supplied schedule. Restricting discovery
     * to aw_com_length discards most of the very MIF/mDNS traffic needed to
     * discover a peer. The sparse native schedule leaves twelve EAWs for STA.
     * Guards restrict transmission, not reception: tune at the slot boundary.
     * The cycles reserved for the AP are the exception.
     */
    const bool inUsableWindow = window.channel != 0;
    if (inUsableWindow) ++_activeEAWVisits;

    /* A null sequence slot means "not available".  It must also mean "STA
     * owns the PHY".  The v9 path could cross an EAW boundary between timer
     * ticks and leave the radio parked on the previous AWDL channel because
     * offChannelWanted is false when channel==0. */
    if (!window.channel) {
        if (_backend->staTxBlockedByAWDL()) {
            _backend->restoreSTAChannelAfterAWDL();
            ++_nullSlotStaRestores;
        }
        _lastChannelResult = kIOReturnSuccess;
    } else {
        _lastChannelResult = _backend->setAWDLChannel(window.channel);
        if (_lastChannelResult != kIOReturnSuccess && _backend->staTxBlockedByAWDL())
            _backend->restoreSTAChannelAfterAWDL();
    }

    // A channel hop may cross the edge of the common window. Never send using
    // the timestamp/channel decision made before the retune completed.
    now = nowUS();
    auto after = currentWindow(now);
    bool ready = after.channel && _lastChannelResult == kIOReturnSuccess &&
        after.slot == window.slot && after.channel == window.channel &&
        RTW88AWDL::insideGuard(after) && _backend->canTransmitAWDL();
    if (!after.channel && _backend->staTxBlockedByAWDL()) {
        _backend->restoreSTAChannelAfterAWDL();
        ++_nullSlotStaRestores;
    } else if (after.channel != window.channel && _backend->staTxBlockedByAWDL()) {
        _backend->restoreSTAChannelAfterAWDL();
    }
    // A TX guard or a full DMA ring must not cancel a valid RX window.
    if (ready) {
        /* IO80211/BPF-generated management frames are authoritative control
         * traffic. Queue them from bpfOutputPacket and emit them only while
         * the single RTL PHY actually owns an AWDL availability window. */
        drainActions(now);
        auto refresh = [&]() -> bool {
            now = nowUS();
            after = currentWindow(now);
            return after.slot == window.slot && after.channel == window.channel &&
                RTW88AWDL::insideGuard(after) && _backend->canTransmitAWDL();
        };
        if (!refresh()) { arm(1); return false; }
        if (_nativeSchedule) {
            /* OWL/OpenAWDL uses independent action-frame cadences: PSFs are
             * periodic, while one MIF is emitted per EAW. Place the MIF near
             * the common-window center, and continue receiving for the rest
             * of the advertised EAW. */
            const uint64_t commonCenterUS = (uint64_t(_action.commonLength) * 1024) / 2;
            const uint32_t eaw = _action.presence ? uint32_t(after.aw / _action.presence) : 0;
            const bool mifDue = (!_lastMIFEAWValid || eaw != _lastMIFEAW) &&
                after.elapsedUS >= commonCenterUS;
            if (mifDue) {
                uint32_t frameLength=(uint32_t)RTW88AWDL::buildNativeAction(
                    _txBuffer,RTW88AWDL::MaxFrame,_localAddress,_action,3);
                RTW88AWDL::stamp(_txBuffer,_action,after,now,_actionSequence++);
                if (frameLength && _backend->txRawManagementFrame(_txBuffer,frameLength)) {
                    ++_actionTx; ++_mifTx;
                    _lastMIFEAW=eaw; _lastMIFEAWValid=true;
                }
            }
            if (refresh() && now >= _nextPSFUS) {
                uint32_t frameLength=(uint32_t)RTW88AWDL::buildNativeAction(
                    _txBuffer,RTW88AWDL::MaxFrame,_localAddress,_action,0);
                RTW88AWDL::stamp(_txBuffer,_action,after,now,_actionSequence++);
                if (frameLength && _backend->txRawManagementFrame(_txBuffer,frameLength)) {
                    ++_actionTx; ++_psfTx;
                    _nextPSFUS = now + uint64_t(_action.afPeriod) * 1024;
                }
            }
        } else if (now >= _nextActionUS) {
            memcpy(_txBuffer, _airTemplate, _airTemplateLength);
            RTW88AWDL::stamp(_txBuffer, _action, after, now, _actionSequence++);
            if (_airTemplateLength &&
                _backend->txRawManagementFrame(_txBuffer, _airTemplateLength)) ++_actionTx;
            _nextActionUS = now + uint64_t(_action.afPeriod) * 1024;
        }
        if (refresh()) drainData(now, after);
    } else {
        if (_actionQueueCount) {
            PendingAction &head = _pendingActions[_actionQueueHead];
            if (head.packet && now > head.queuedUS + 750000ULL) {
                mbuf_freem(head.packet); head = {};
                _actionQueueHead = uint8_t((_actionQueueHead + 1) % 32);
                --_actionQueueCount; ++_appleActionDropped;
            }
        }
        if (inUsableWindow) ++_blockedWindows;
        else ++_windowSkips;
        // Expire old packets even while STA owns the radio.
        for (auto &entry : _pending) {
            if (entry.packet && now > entry.queuedUS + 1200000ULL) {
                // Keep queue invariants: drainData expires without transmitting
                // with a zero channel and a non-multicast slot.
                RTW88AWDL::Window unavailable; unavailable.slot = 1;
                drainData(now, unavailable);
                break;
            }
        }
    }
    if (now >= _lastStatsUS + 1000000) { publishStats(); _lastStatsUS = now; }
    /* Connected coexistence needs sub-window resolution: a 16 ms retry can
     * miss an entire 16-TU common window. */
    arm(sta ? 4 : (_lastChannelResult == kIOReturnSuccess ? 2 : 16));
    return ready;
    });
}
