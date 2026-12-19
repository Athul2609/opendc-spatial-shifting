/*
 * Copyright (c) 2025 AtLarge Research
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

package org.opendc.simulator.compute.scheduler

import org.opendc.simulator.compute.infrastructure.SimHost
import org.opendc.simulator.compute.scheduler.filters.HostFilter
import org.opendc.simulator.compute.scheduler.scoring.CarbonSite
import org.opendc.simulator.compute.scheduler.scoring.TaskScorer
import org.opendc.simulator.compute.task.SimTask
import java.util.function.LongToDoubleFunction

/**
 * A two-level scheduler: a region picker chooses the region a task runs in, and a local scheduler in that region
 * chooses the host.
 *
 * - A **region** is a group of hosts that share one carbon trace: the hosts with the same [SimHost.carbonKey], in
 *   practice the data centers of one region. Regions are kept in the order their first host was added, which is the
 *   order of the data centers in the topology.
 * - Each region has a **local scheduler** that sees only that region's hosts and knows nothing about carbon: a
 *   [FilterScheduler] with the [filters] and no weighers, which returns the first host with room for the task, by host
 *   id, or none.
 * - The **region picker** ([picker]) sees only region-level information: each region's carbon intensity now and its
 *   carbon forecast. It scores the regions that have room for the task, and the lowest score wins; on a tie, the
 *   region that comes first in the order. Which picker is used is the policy:
 *   [org.opendc.simulator.compute.scheduler.scoring.RandomOrderScorer] (P0, carbon-blind),
 *   [org.opendc.simulator.compute.scheduler.scoring.GreedyCarbonScorer] (P1) or
 *   [org.opendc.simulator.compute.scheduler.scoring.DurationCarbonScorer] (P2).
 *
 * **Region restriction**: a task with [SimTask.allowedRegions] is only offered the regions it allows (matched against
 * the region of the hosts, [SimHost.region]); the others are skipped, by both the search and the picker. A task without
 * a restriction may run in any region.
 *
 * A task that finds no (allowed) region with room blocks the queue until room appears.
 *
 * Instrumentation ([stats]): `search_nanos`, the time the local schedulers spend finding a host with room in each
 * region; `decision_nanos`, the time the picker spends choosing among the regions; and `placement_nanos`, the two
 * together.
 *
 * @param filters The filters every local scheduler applies to its hosts.
 * @param picker Scores the regions that have room for a task; the lowest score wins.
 * @param numHosts The expected number of hosts in all regions together.
 */
public class RegionScheduler(
    private val filters: List<HostFilter>,
    public val picker: TaskScorer,
    private val numHosts: Int = 1000,
) : ComputeScheduler, InstrumentedScheduler {
    /** A region: the hosts that share one carbon trace, behind a carbon-blind local scheduler. */
    public class Region internal constructor(
        override val carbonKey: Any,
        internal val local: FilterScheduler,
        /** The region name of the hosts ([SimHost.region]), or null for hosts without one. */
        public val name: String?,
        private val representative: SimHost,
    ) : CarbonSite {
        // Every host of the region gets the same carbon intensity and forecast from the region's trace
        override val carbonIntensity: Double
            get() = representative.carbonIntensity

        override fun meanCarbonIntensity(
            duration: Long,
            error: LongToDoubleFunction?,
        ): Double = representative.meanCarbonIntensity(duration, error)

        override fun toString(): String = "Region($carbonKey)"
    }

    /** The regions, in the order their first host was added. */
    private val regions = ArrayList<Region>()
    private val regionByKey = HashMap<Any, Region>()

    /** The host each region offers for the task being placed, or null if it has no room. */
    private var candidates = arrayOfNulls<SimHost>(0)

    private var attempts = 0L
    private var placements = 0L
    private var searchNanos = 0L
    private var decisionNanos = 0L

    /** The regions, in their fixed order. */
    public val regionList: List<Region> get() = regions

    override fun stats(): Map<String, Number> =
        linkedMapOf(
            "placement_attempts" to attempts,
            "placements" to placements,
            "search_nanos" to searchNanos,
            "decision_nanos" to decisionNanos,
            "placement_nanos" to searchNanos + decisionNanos,
            "regions" to regions.size,
        )

    private fun regionOf(host: SimHost): Region =
        regionByKey.getOrPut(host.carbonKey) {
            Region(host.carbonKey, FilterScheduler(filters, emptyList(), numHosts), host.region, host).also {
                regions.add(it)
                candidates = arrayOfNulls(regions.size)
            }
        }

    override fun addHost(host: SimHost) {
        regionOf(host).local.addHost(host)
    }

    override fun removeHost(host: SimHost) {
        regionByKey[host.carbonKey]?.local?.removeHost(host)
    }

    override fun failHost(host: SimHost) {
        regionByKey[host.carbonKey]?.local?.failHost(host)
    }

    override fun restartHost(host: SimHost) {
        regionByKey[host.carbonKey]?.local?.restartHost(host)
    }

    override fun updateHost(host: SimHost) {
        regionByKey[host.carbonKey]?.local?.updateHost(host)
    }

    override fun select(iter: MutableIterator<SchedulingRequest>): SchedulingResult {
        while (iter.hasNext()) {
            val req = iter.next()
            if (req.isCancelled) {
                iter.remove()
                continue
            }
            val task = req.task
            checkAllowedRegionsExist(task)

            // Search: each region the task allows offers its local scheduler's first host with room, or none
            val searchStart = System.nanoTime()
            for (i in regions.indices) {
                candidates[i] = if (task.allowsRegion(regions[i].name)) regions[i].local.firstFit(task) else null
            }

            // Decision: the picker scores the regions with room; the lowest score wins, ties go to the earlier region
            val decisionStart = System.nanoTime()
            picker.begin(task)
            var best = -1
            var bestScore = Double.POSITIVE_INFINITY
            for (i in regions.indices) {
                if (candidates[i] == null) {
                    continue
                }
                val score = picker.score(regions[i], task)
                if (best < 0 || score < bestScore) {
                    best = i
                    bestScore = score
                }
            }
            val end = System.nanoTime()

            searchNanos += decisionStart - searchStart
            decisionNanos += end - decisionStart
            attempts++
            if (best < 0) {
                return SchedulingResult(SchedulingResultType.FAILURE, null, req)
            }

            placements++
            iter.remove()
            return SchedulingResult(SchedulingResultType.SUCCESS, candidates[best], req)
        }

        return SchedulingResult(SchedulingResultType.EMPTY)
    }

    /**
     * A restricted task none of whose regions exist could never be placed and would block the queue forever, so this
     * fails instead.
     */
    private fun checkAllowedRegionsExist(task: SimTask) {
        val allowed = task.allowedRegions ?: return
        check(regions.any { task.allowsRegion(it.name) }) {
            "Task ${task.id} may only run in ${allowed.joinToString()}, but the regions are ${regions.joinToString { it.name.toString() }}"
        }
    }

    override fun toString(): String = "RegionScheduler(picker=$picker)"
}
