/*
 * Copyright (c) 2024 AtLarge Research
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */

package org.opendc.simulator.compute.carbon;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.function.LongToDoubleFunction;
import org.opendc.simulator.compute.power.PowerSourceNode;
import org.opendc.simulator.flow.engine.FlowEngine;
import org.opendc.simulator.flow.graph.FlowEdge;
import org.opendc.simulator.flow.graph.FlowNode;

/**
 * CarbonNode used to provide the Carbon Intensity of a {@link PowerSourceNode}
 * A CarbonNode is based on a list of {@link CarbonFragment} that define the carbon intensity at specific time frames.
 */
public class CarbonNode extends FlowNode {

    private final ArrayList<CarbonReceiver> receivers = new ArrayList<>();

    private static final long HOUR_MS = 60L * 60L * 1000L;

    private final long startTime; // The absolute timestamp on which the workload started

    private final List<CarbonFragment> fragments;
    private CarbonFragment current_fragment;

    private int fragment_index;

    /**
     * Construct a CarbonNode
     *
     * @param engine The {@link FlowEngine} the node belongs to
     * @param carbonFragments A list of Carbon Fragments defining the carbon intensity at different time frames
     * @param startTime The start time of the simulation. This is used to go from relative time (used by the clock)
     *                  to absolute time (used by carbon fragments).
     */
    public CarbonNode(FlowEngine engine, List<CarbonFragment> carbonFragments, long startTime) {
        super(engine);

        this.startTime = startTime;
        this.fragments = carbonFragments;

        this.fragment_index = 0;
        this.current_fragment = this.fragments.get(this.fragment_index);
        this.pushCarbonIntensity(this.current_fragment.getCarbonIntensity());
    }

    public void close() {
        for (CarbonReceiver receiver : receivers) {
            receiver.removeCarbonNode(this);
        }

        receivers.clear();

        this.closeNode();
    }

    /**
     * Convert the given relative time to the absolute time by adding the start of workload
     */
    private long getAbsoluteTime(long time) {
        return time + startTime;
    }

    /**
     * Convert the given absolute time to the relative time by subtracting the start of workload
     */
    private long getRelativeTime(long time) {
        return time - startTime;
    }

    /**
     * Traverse the fragments to find the fragment that matches the given absoluteTime
     */
    private void findCorrectFragment(long absoluteTime) {
        // Traverse to the previous fragment, until you reach the correct fragment
        while (absoluteTime < this.current_fragment.getStartTime()) {
            this.current_fragment = fragments.get(--this.fragment_index);
        }

        // Traverse to the next fragment, until you reach the correct fragment
        while (absoluteTime >= this.current_fragment.getEndTime()) {
            this.current_fragment = fragments.get(++this.fragment_index);
        }
    }

    @Override
    public long onUpdate(long now) {
        long absolute_time = getAbsoluteTime(now);

        // Check if the current fragment is still the correct fragment,
        // Otherwise, find the correct fragment.
        if ((absolute_time < current_fragment.getStartTime()) || (absolute_time >= current_fragment.getEndTime())) {
            this.findCorrectFragment(absolute_time);

            pushCarbonIntensity(current_fragment.getCarbonIntensity());
        }

        // Update again at the end of this fragment
        return getRelativeTime(current_fragment.getEndTime());
    }

    private void pushCarbonIntensity(double carbonIntensity) {
        for (CarbonReceiver receiver : this.receivers) {
            receiver.updateCarbonIntensity(carbonIntensity);
        }
    }

    public void addReceiver(CarbonReceiver receiver) {
        if (receiver == null) {
            return;
        }
        this.receivers.add(receiver);

        receiver.setCarbonNode(this);

        receiver.updateCarbonIntensity(this.current_fragment.getCarbonIntensity());
    }

    public double[] getForecast(int forecastSize) {
        return this.fragments
                .subList(
                        Math.min(this.fragment_index + 1, this.fragments.size() - 1),
                        Math.min(this.fragment_index + forecastSize, this.fragments.size()))
                .stream()
                .mapToDouble(CarbonFragment::getCarbonIntensity)
                .toArray();
    }

    /**
     * The time-weighted mean carbon intensity the trace gives over the next [duration] ms, from now until now plus
     * [duration]. Past the end of the trace, the last fragment holds. A duration of 0 gives the current intensity.
     *
     * With an [error], it is a forecast with an error: the intensity in each hour of the window is multiplied by [error]
     * applied to that hour's lead time, the whole hours from now (the first hour of the window has lead time 0). The
     * trace itself, and the intensity the node pushes to its receivers, are not affected.
     *
     * @param duration The length of the window, in ms. Must not be negative.
     * @param error The factor the true intensity is multiplied by, by lead time in hours; null for an exact forecast.
     */
    public double getMeanCarbonIntensity(long duration, LongToDoubleFunction error) {
        if (duration < 0) {
            throw new IllegalArgumentException("The duration must not be negative, but is " + duration);
        }

        long start = getAbsoluteTime(this.clock.millis());
        int first = indexAt(start);
        if (duration == 0) {
            return this.fragments.get(first).getCarbonIntensity();
        }
        long end = start + duration;

        // Read only the fragments in the window, starting at the one that covers now
        double weighted = 0.0;
        for (int index = first; index < this.fragments.size(); index++) {
            CarbonFragment fragment = this.fragments.get(index);
            if (fragment.getStartTime() >= end) {
                break;
            }

            long from = Math.max(fragment.getStartTime(), start);
            long to = index == this.fragments.size() - 1 ? end : Math.min(fragment.getEndTime(), end);
            if (to > from) {
                double intensity = fragment.getCarbonIntensity();
                if (error == null) {
                    weighted += (double) (to - from) * intensity;
                } else {
                    // Hour by hour of lead time, however long the fragment
                    for (long t = from; t < to; ) {
                        long lead = (t - start) / HOUR_MS;
                        long next = Math.min(to, start + (lead + 1) * HOUR_MS);
                        weighted += (double) (next - t) * intensity * error.applyAsDouble(lead);
                        t = next;
                    }
                }
            }
        }
        return weighted / duration;
    }

    /**
     * The index of the fragment that covers [absoluteTime]: the current fragment when it does, which is the usual case,
     * and otherwise the last fragment that starts at or before it, found by binary search. That happens before the
     * node's first update, when it still points at the first fragment of the trace, and at a fragment boundary before
     * the node has moved on. Times before the trace give the first fragment.
     */
    private int indexAt(long absoluteTime) {
        CarbonFragment current = this.fragments.get(this.fragment_index);
        if (absoluteTime >= current.getStartTime() && absoluteTime < current.getEndTime()) {
            return this.fragment_index;
        }

        int low = 0;
        int high = this.fragments.size() - 1;
        while (low < high) {
            int mid = (low + high + 1) >>> 1;
            if (this.fragments.get(mid).getStartTime() <= absoluteTime) {
                low = mid;
            } else {
                high = mid - 1;
            }
        }
        return low;
    }

    public static <T, U> List<U> castList(List<T> list, Class<U> clazz) {
        List<U> result = new ArrayList<>();
        for (T element : list) {
            result.add(clazz.cast(element));
        }
        return result;
    }

    @Override
    public Map<FlowEdge.NodeType, List<FlowEdge>> getConnectedEdges() {
        return Map.of();
    }
}
