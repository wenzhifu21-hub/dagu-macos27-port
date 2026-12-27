/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Run the real CoreAudio callbacks against the pure half of DaguAudioStream.cpp.
 * No Initialize, StartIO, IOKit connections, amplifier, or microphone access. */
#include <assert.h>
#include <stdlib.h>
#include "../userland/DaguAudioPlugIn.c"
#include "DaguAudioStream.h"

#if !TARGET_OS_OSX || defined(KERNEL) || defined(DAGU_AUDIO_KERNEL)
#error This test needs the macOS host SDK and the device-free stream helpers.
#endif

int main(void)
{
    const UINT64 start = DAGU_AUDIO_RING_FRAMES - 1u;
    AudioServerPlugInIOCycleInfo info = {0};
    info.mOutputTime.mSampleTime = info.mInputTime.mSampleTime = (Float64)start;
    gControl = calloc(1, DAGU_AUDIO_CONTROL_BYTES);
    gOut = calloc(1, kOutRingBytes);
    gIn = calloc(1, kInRingBytes);
    assert(gControl && gOut && gIn);
    gControl->ticks_per_frame_q32 = dagu_audio_stream_ticks_per_frame_q32(24000000u, 48000u);
    gHostTicksPerFrame = (Float64)gControl->ticks_per_frame_q32 / 4294967296.0;
    assert(gHostTicksPerFrame == 500.0);
    gControl->out_anchor_host = gControl->in_anchor_host = mach_absolute_time();
    gCurrentGain = gVolume = 1.0f;
    diagPage()->io_writes = 1; /* skip unrelated host thread telemetry */
    setHostClock();
    assert(diagPage()->host_clock_result == -2 && !gConnect);

    /* Write across the ring boundary. The third frame must be silence, even
     * when the ring still contains old samples from the preceding lap. */
    Float32 mix[] = {0.5f, -0.25f, 2.0f, -2.0f, 0.25f, -0.5f, 0.0f, 1.0f};
    INT16 tdm[12];
    const INT16 expected[] = {-8191, 16383, 32767, -32768, -16383, 8191, 0, 32767, 0, 0, 0, 0};
    gOut[4] = 123;
    assert(DoIOOperation(NULL, kSpeakerDevice, kOutStream, 0,
                         kAudioServerPlugInIOOperationWriteMix, 2, &info, mix, NULL) == 0);
    assert(gControl->out_written == start + 2);
    assert(dagu_audio_stream_consume_ring_to_tdm4(gOut, DAGU_AUDIO_RING_FRAMES,
                                                  start, gControl->out_written, tdm, 3) == 2);
    assert(memcmp(tdm, expected, sizeof(expected)) == 0);
    Float32 overlap[] = {1.0f, -1.0f, 0.0f, 0.0f};
    assert(DoIOOperation(NULL, kSpeakerDevice, kOutStream, 0,
                         kAudioServerPlugInIOOperationWriteMix, 1, &info, overlap, NULL) == 0);
    assert(diagPage()->overlaps == 1 && gControl->out_written == start + 2);
    assert(gOut[start * 4] == 32767 && gOut[start * 4 + 1] == -32768);

    const INT16 pcm[] = {16384, -16384, 8192, -8192};
    Float32 input[] = {1, 1, 1, 1, 1, 1};
    gInAvailable = true;
    atomic_store(&gMicRoutePacked, (2u << 8) | 0x10u);
    dagu_audio_stream_produce_stereo_to_ring(gIn, DAGU_AUDIO_RING_FRAMES, start, pcm, 2);
    gControl->in_written = start + 2;
    gControl->state = DAGU_AUDIO_STATE_IN_RUNNING;
    assert(DoIOOperation(NULL, kMicDevice, kInStream, 0, kAudioServerPlugInIOOperationReadInput,
                         3, &info, input, NULL) == 0);
    assert(input[0] == 0.5f && input[1] == -0.5f && input[2] == 0.25f && input[3] == -0.25f);
    assert(input[4] == 0 && input[5] == 0 && diagPage()->in_misses == 1);
    assert(!gConnect);
    free(gIn);
    free(gOut);
    free(gControl);
    return 0;
}
