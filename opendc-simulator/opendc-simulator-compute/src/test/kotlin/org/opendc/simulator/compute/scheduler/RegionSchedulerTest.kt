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

import io.mockk.every
import io.mockk.mockk
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNotEquals
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertThrows
import org.junit.jupiter.api.Test
import org.opendc.common.units.DataSize
import org.opendc.common.units.Frequency
import org.opendc.common.units.TimeDelta
import org.opendc.common.units.Timestamp
import org.opendc.simulator.compute.carbon.CarbonFragment
import org.opendc.simulator.compute.carbon.CarbonNode
import org.opendc.simulator.compute.infrastructure.SimHost
import org.opendc.simulator.compute.models.CpuModel
import org.opendc.simulator.compute.models.MachineModel
import org.opendc.simulator.compute.models.MemoryUnit
import org.opendc.simulator.compute.power.PowerModel
import org.opendc.simulator.compute.scheduler.filters.ComputeFilter
import org.opendc.simulator.compute.scheduler.filters.VCpuFilter
import org.opendc.simulator.compute.scheduler.scoring.DurationCarbonScorer
import org.opendc.simulator.compute.scheduler.scoring.GreedyCarbonScorer
import org.opendc.simulator.compute.scheduler.scoring.RandomOrderScorer
import org.opendc.simulator.compute.scheduler.scoring.TaskScorer
import org.opendc.simulator.compute.task.SimTask
import org.opendc.simulator.flow.engine.FlowEngine
import org.opendc.simulator.flow.graph.FlowDistributor
import org.opendc.simulator.flow.graph.distributionPolicies.FlowDistributorFactory
import java.time.Instant
import java.time.InstantSource

/**
 * Test suite for the [RegionScheduler]: a region picker chooses among the regions with room, and a carbon-blind local
 * scheduler per region chooses the host.
 */
internal class RegionSchedulerTest {
    @Test
    fun testRegionsKeepTheOrderTheirFirstHostWasAdded() {
        val b = host(5, trace(0L to 100.0), region = "B")
        val a = host(1, trace(0L to 100.0), region = "A")
        val scheduler = scheduler(GreedyCarbonScorer(), b, a)

        // Both regions score the same, so the task goes to the region added first
        assertEquals(listOf("B", "A"), scheduler.regionList.map { it.carbonKey })
        assertEquals(b, scheduler.select(request(task(HOUR))).host)
    }

    @Test
    fun testLocalSchedulerTakesTheLowestIdHostWithRoom() {
        val carbon = trace(0L to 100.0)
        val second = host(1, carbon, region = "A")
        val first = host(0, carbon, region = "A")
        val scheduler = scheduler(GreedyCarbonScorer(), second, first)

        assertEquals(first, scheduler.select(request(task(HOUR))).host)
    }

    @Test
    fun testPickerSkipsARegionWithoutRoom() {
        // The host in A has 4 cores and the one in B 8, so a 6-core task fits only in B, although A is cleaner
        val a = host(0, trace(0L to 10.0), region = "A", cores = 4)
        val b = host(1, trace(0L to 500.0), region = "B", cores = 8)
        val scheduler = scheduler(GreedyCarbonScorer(), a, b)

        assertEquals(a, scheduler.select(request(task(HOUR, cores = 2))).host)
        assertEquals(b, scheduler.select(request(task(HOUR, cores = 6))).host)
    }

    @Test
    fun testGreedyPicksTheCleanestRegionNowAndTiesGoToTheFirst() {
        val a = host(0, trace(0L to 200.0), region = "A")
        val b = host(1, trace(0L to 100.0), region = "B")
        assertEquals(b, scheduler(GreedyCarbonScorer(), a, b).select(request(task(HOUR))).host)

        val c = host(2, trace(0L to 100.0), region = "C")
        val d = host(3, trace(0L to 100.0), region = "D")
        assertEquals(c, scheduler(GreedyCarbonScorer(), c, d).select(request(task(HOUR))).host)
    }

    @Test
    fun testDurationPickerChoosesTheCleanestRegionWithRoomOverTheRun() {
        val carbonA = trace(0L to 50.0, HOUR to 500.0)
        val carbonB = trace(0L to 200.0)
        val carbonC = trace(0L to 10.0)
        val scorer = DurationCarbonScorer(nowWeight = 0.0, forecastWeight = 1.0)
        val hosts =
            arrayOf(
                host(0, carbonA, "A"),
                host(1, carbonA, "A"),
                host(2, carbonB, "B"),
                // C is the cleanest but has no room for an 8-core task
                host(3, carbonC, "C", cores = 4),
            )
        val placed = scheduler(scorer, *hosts).select(request(task(10 * HOUR, cores = 8))).host

        // A is cleaner now but dirty for most of the 10 hours
        assertEquals(hosts[2], placed)
    }

    @Test
    fun testNoRegionWithRoomFails() {
        val scheduler = scheduler(GreedyCarbonScorer(), host(0, trace(0L to 100.0), region = "A", cores = 4))
        val result = scheduler.select(request(task(HOUR, cores = 8)))

        assertEquals(SchedulingResultType.FAILURE, result.resultType)
        assertNull(result.host)
        assertEquals(1L, scheduler.stats()["placement_attempts"])
        assertEquals(0L, scheduler.stats()["placements"])
    }

    @Test
    fun testRegionRestrictionOnlyOffersTheAllowedRegions() {
        val a = host(0, trace(0L to 10.0), region = "A")
        val b = host(1, trace(0L to 200.0), region = "B")
        val c = host(2, trace(0L to 100.0), region = "C")
        val scheduler = scheduler(GreedyCarbonScorer(), a, b, c)

        // Without a restriction the cleanest region wins; with one, the cleanest of the allowed regions
        assertEquals(a, scheduler.select(request(task(HOUR))).host)
        assertEquals(c, scheduler.select(request(task(HOUR, regions = arrayOf("B", "C")))).host)
        assertEquals(b, scheduler.select(request(task(HOUR, regions = arrayOf("B")))).host)
    }

    @Test
    fun testRestrictedTaskWaitsWhenItsRegionsHaveNoRoom() {
        // A has room but is not allowed; B is allowed but too small
        val a = host(0, trace(0L to 10.0), region = "A", cores = 8)
        val b = host(1, trace(0L to 100.0), region = "B", cores = 4)
        val result = scheduler(GreedyCarbonScorer(), a, b).select(request(task(HOUR, cores = 6, regions = arrayOf("B"))))

        assertEquals(SchedulingResultType.FAILURE, result.resultType)
        assertNull(result.host)
    }

    @Test
    fun testRestrictionToAnUnknownRegionFails() {
        val scheduler = scheduler(GreedyCarbonScorer(), host(0, trace(0L to 100.0), region = "A"))

        assertThrows(IllegalStateException::class.java) {
            scheduler.select(request(task(HOUR, regions = arrayOf("Z"))))
        }
    }

    @Test
    fun testStatsSplitSearchAndDecision() {
        val scheduler = scheduler(GreedyCarbonScorer(), host(0, trace(0L to 100.0), region = "A"))
        scheduler.select(request(task(HOUR)))
        val stats = scheduler.stats()

        assertEquals(stats.getValue("search_nanos").toLong() + stats.getValue("decision_nanos").toLong(), stats["placement_nanos"])
        assertEquals(1, stats["regions"])
        assertEquals(1L, stats["placements"])
    }

    @Test
    fun testRandomOrderIsReproducibleAndDependsOnTheSeed() {
        val scorer = RandomOrderScorer(seed = 1)
        val regions = listOf("A", "B", "C", "D")

        // The same seed, task and region always give the same score
        assertEquals(regions.map { scorer.scoreOf(7, it) }, regions.map { RandomOrderScorer(seed = 1).scoreOf(7, it) })
        // Another seed or another task gives another order
        assertNotEquals(regions.map { scorer.scoreOf(7, it) }, regions.map { RandomOrderScorer(seed = 2).scoreOf(7, it) })
        assertNotEquals(regions.map { scorer.scoreOf(7, it) }, regions.map { scorer.scoreOf(8, it) })

        // The region with the lowest score is chosen
        val hosts = regions.mapIndexed { i, r -> host(i, trace(0L to 100.0), region = r) }.toTypedArray()
        val expected = hosts[regions.indices.minBy { scorer.scoreOf(0, regions[it]) }]
        assertEquals(expected, scheduler(scorer, *hosts).select(request(task(HOUR))).host)
    }

    private fun scheduler(
        picker: TaskScorer,
        vararg hosts: SimHost,
    ): RegionScheduler {
        val scheduler = RegionScheduler(listOf(ComputeFilter(), VCpuFilter(1.0)), picker)
        hosts.forEach(scheduler::addHost)
        return scheduler
    }

    /** A carbon trace at the start of the simulation in which the intensity changes at the given times, held after the last. */
    private fun trace(vararg points: Pair<Long, Double>): CarbonNode {
        val fragments =
            points.mapIndexed { i, (start, intensity) ->
                CarbonFragment(start, points.getOrNull(i + 1)?.first ?: Long.MAX_VALUE, intensity)
            }
        val clock = mockk<InstantSource>()
        every { clock.millis() } returns 0
        val engine = mockk<FlowEngine>(relaxed = true)
        every { engine.clock } returns clock
        return CarbonNode(engine, fragments, 0)
    }

    /** A real host with a mocked engine, subscribed to [carbon] like the hosts of a data center. */
    private fun host(
        id: Int,
        carbon: CarbonNode,
        region: String? = null,
        cores: Int = 8,
    ): SimHost {
        val machine =
            MachineModel(
                CpuModel(0, cores, 2600.0, "vendor", "model", "arch"),
                MemoryUnit("vendor", "model", 3200.0, 16_384),
                null,
                FlowDistributorFactory.DistributionPolicy.MAX_MIN_FAIRNESS,
                FlowDistributorFactory.DistributionPolicy.MAX_MIN_FAIRNESS,
            )
        val host =
            SimHost(
                id,
                "H$id",
                0,
                InstantSource.fixed(Instant.EPOCH),
                mockk<FlowEngine>(relaxed = true),
                machine,
                mockk<PowerModel>(relaxed = true),
                null,
                0.0,
                1.0,
                mockk<FlowDistributor>(relaxed = true),
                region,
            )
        // Every host its own group of empty hosts, as the provisioning step numbers hosts of different models
        host.modelId = id
        carbon.addReceiver(host)
        return host
    }

    private fun task(
        duration: Long,
        cores: Int = 1,
        regions: Array<String>? = null,
    ): SimTask =
        SimTask(
            0,
            Timestamp.zero,
            TimeDelta.ofMs(duration),
            cores,
            Frequency.ofMHz(2600.0),
            DataSize.ofMiB(1024),
            0,
            Frequency.zero,
            DataSize.zero,
            null,
            false,
            Timestamp.ofEpochMs(Long.MAX_VALUE),
            null,
            null,
            regions,
        )

    private fun request(task: SimTask): MutableIterator<SchedulingRequest> =
        mutableListOf(
            SchedulingRequest(task, Timestamp.zero),
        ).iterator()

    private companion object {
        const val HOUR = 60 * 60 * 1000L
    }
}
