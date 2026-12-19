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
import org.junit.jupiter.api.Assertions.assertTrue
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
import org.opendc.simulator.compute.scheduler.scoring.PlacementNoise
import org.opendc.simulator.compute.scheduler.scoring.RandomPlacementNoise
import org.opendc.simulator.compute.scheduler.scoring.TaskScorer
import org.opendc.simulator.compute.task.SimTask
import org.opendc.simulator.flow.engine.FlowEngine
import org.opendc.simulator.flow.graph.FlowDistributor
import org.opendc.simulator.flow.graph.distributionPolicies.FlowDistributorFactory
import java.time.Instant
import java.time.InstantSource
import java.util.function.LongToDoubleFunction
import kotlin.math.abs

/**
 * Test suite for [PlacementNoise]: noisy durations and forecasts change what the scorers decide, not what the tasks do.
 */
internal class PlacementNoiseTest {
    private val clock: InstantSource = InstantSource.fixed(Instant.EPOCH)

    @Test
    fun testWithoutNoiseDurationsAndForecastsAreExact() {
        val noise = RandomPlacementNoise(clock, seed = 1)

        assertEquals(3 * HOUR, noise.perceivedDuration(task(3 * HOUR, id = 7)))
        assertNull(noise.forecastError("A"))
    }

    @Test
    fun testDurationFactorIsLognormalWithMeanOne() {
        for (sigma in listOf(0.5, 1.0)) {
            val noise = RandomPlacementNoise(clock, seed = 42, durationSigma = sigma)
            val factors = (0 until 40_000).map { noise.durationFactor(it) }
            val mean = factors.average()
            val logs = factors.map { kotlin.math.ln(it) }
            val logMean = logs.average()
            val logSd = kotlin.math.sqrt(logs.sumOf { (it - logMean) * (it - logMean) } / logs.size)

            assertTrue(abs(mean - 1.0) < 0.03, "sigma $sigma: mean factor $mean")
            assertTrue(abs(logMean + sigma * sigma / 2) < 0.02, "sigma $sigma: mean of the log $logMean")
            assertTrue(abs(logSd - sigma) < 0.02, "sigma $sigma: sd of the log $logSd")
        }
    }

    @Test
    fun testDurationFactorIsFixedPerTaskAndSeed() {
        val a = RandomPlacementNoise(clock, seed = 42, durationSigma = 0.5)
        val b = RandomPlacementNoise(clock, seed = 42, durationSigma = 0.5)
        val other = RandomPlacementNoise(clock, seed = 43, durationSigma = 0.5)

        assertEquals(a.perceivedDuration(task(HOUR, id = 5)), b.perceivedDuration(task(HOUR, id = 5)))
        assertNotEquals(a.durationFactor(5), a.durationFactor(6))
        assertNotEquals(a.durationFactor(5), other.durationFactor(5))
    }

    @Test
    fun testForecastErrorGrowsWithLeadTimeInOneDirection() {
        val noise = RandomPlacementNoise(clock, seed = 42, forecastError = 0.1)
        val error = noise.forecastError("A")!!

        assertEquals(1.0, error.applyAsDouble(0))
        val day = error.applyAsDouble(24)
        assertTrue(abs(day - 1.1) < 1e-9 || abs(day - 0.9) < 1e-9, "a day ahead: $day")
        // The same direction at every lead time of one forecast, and for another forecast in the same hour
        assertEquals(1.0 + 2 * (day - 1.0), error.applyAsDouble(48), 1e-9)
        assertEquals(day, noise.forecastError("A")!!.applyAsDouble(24))
    }

    @Test
    fun testForecastDirectionVariesAcrossRegionsAndHours() {
        val directions =
            (0 until 200).map { hour ->
                val at = InstantSource.fixed(Instant.ofEpochMilli(hour * HOUR))
                RandomPlacementNoise(at, seed = 42, forecastError = 0.1).forecastError("A")!!.applyAsDouble(24) > 1.0
            }
        val up = directions.count { it }
        assertTrue(up in 70..130, "$up of 200 forecasts lean high")
    }

    @Test
    fun testForecastNeverGoesBelowZero() {
        val error = RandomPlacementNoise(clock, seed = 42, forecastError = 0.2).forecastError("A")!!
        assertTrue((0L..2000L).all { error.applyAsDouble(it) >= 0.0 })
    }

    @Test
    fun testMeanQueryAppliesTheErrorPerLeadHour() {
        val carbon = trace(0L to 100.0)
        // 10 % per day, leaning high: hour L counts as 100 * (1 + 0.1 * L / 24)
        val error = LongToDoubleFunction { lead -> 1.0 + 0.1 * lead / 24.0 }

        // Over 48 hours the lead times 0..47 average 23.5
        assertEquals(100.0 * (1.0 + 0.1 * 23.5 / 24.0), carbon.getMeanCarbonIntensity(48 * HOUR, error), 1e-9)
        // The true mean is unchanged
        assertEquals(100.0, carbon.getMeanCarbonIntensity(48 * HOUR, null))
    }

    @Test
    fun testScorerForecastsOverThePerceivedDuration() {
        // The scorer believes every task is a tenth as long as it is
        val shrink =
            object : PlacementNoise {
                override fun perceivedDuration(task: SimTask): Long = task.duration.toMsLong() / 10

                override fun forecastError(key: Any): LongToDoubleFunction? = null
            }
        // A is clean for an hour and dirty after, B steady: a 10-hour task belongs in B, but looks like 1 hour
        val a = host(0, trace(0L to 50.0, HOUR to 500.0), "A")
        val b = host(1, trace(0L to 200.0), "B")
        assertEquals(b, scheduler(DurationCarbonScorer(0.0, 1.0), a, b).select(request(task(10 * HOUR))).host)
        assertEquals(a, scheduler(DurationCarbonScorer(0.0, 1.0, shrink), a, b).select(request(task(10 * HOUR))).host)
    }

    private fun scheduler(
        picker: TaskScorer,
        vararg hosts: SimHost,
    ): RegionScheduler {
        val scheduler = RegionScheduler(listOf(ComputeFilter(), VCpuFilter(1.0)), picker)
        hosts.forEach(scheduler::addHost)
        return scheduler
    }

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

    private fun host(
        id: Int,
        carbon: CarbonNode,
        region: String,
    ): SimHost {
        val machine =
            MachineModel(
                CpuModel(0, 8, 2600.0, "vendor", "model", "arch"),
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
        host.modelId = id
        carbon.addReceiver(host)
        return host
    }

    private fun task(
        duration: Long,
        id: Int = 0,
    ): SimTask =
        SimTask(
            id,
            Timestamp.zero,
            TimeDelta.ofMs(duration),
            1,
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
        )

    private fun request(task: SimTask): MutableIterator<SchedulingRequest> =
        mutableListOf(
            SchedulingRequest(task, Timestamp.zero),
        ).iterator()

    private companion object {
        const val HOUR = 60 * 60 * 1000L
    }
}
