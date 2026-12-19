/*
 * Copyright (c) 2026 AtLarge Research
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

package org.opendc.sdk.runner.base

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertAll
import org.opendc.common.units.DataSize
import org.opendc.common.units.Frequency
import org.opendc.common.units.Power
import org.opendc.common.units.Timestamp
import org.opendc.sdk.model.carbon.CarbonIntensitySpec
import org.opendc.sdk.model.carbon.InlineTraceBasedCarbonSpec
import org.opendc.sdk.model.scheduler.ComputeHostFilterSpec
import org.opendc.sdk.model.scheduler.DurationCarbonScorerSpec
import org.opendc.sdk.model.scheduler.GreedyCarbonScorerSpec
import org.opendc.sdk.model.scheduler.RamFilterSpec
import org.opendc.sdk.model.scheduler.RegionAllocationPolicySpec
import org.opendc.sdk.model.scheduler.VCpuFilterSpec
import org.opendc.sdk.model.topology.ClusterSpec
import org.opendc.sdk.model.topology.CpuSpec
import org.opendc.sdk.model.topology.DataCenterSpec
import org.opendc.sdk.model.topology.HostSpec
import org.opendc.sdk.model.topology.LinearPowerModelSpec
import org.opendc.sdk.model.topology.MemorySpec
import org.opendc.sdk.model.topology.PowerSourceSpec
import org.opendc.sdk.model.topology.TopologySpec
import org.opendc.sdk.runner.base.harness.MINUTE
import org.opendc.sdk.runner.base.harness.TestMetricExporter
import org.opendc.sdk.runner.base.harness.createTestTask
import org.opendc.sdk.runner.base.harness.fragment
import org.opendc.sdk.runner.base.harness.runTest

/**
 * End-to-end tests of the region policy with a duration-aware picker (P2): each task goes to the data center with the
 * cleanest energy over its own run. Each data center is its own region. Data center A is the cleanest for the first hour and dirty after; B is in between throughout. Each has one
 * host, named after it, with four 2 GHz cores, so both tasks fit in either data center.
 */
class DurationAwareSelectionTest {
    private val topology =
        TopologySpec(
            listOf(
                dataCenter(A, trace(0L to 50.0, 60 * MINUTE to 500.0)),
                dataCenter(B, trace(0L to 200.0)),
            ),
        )

    /** A 10-minute and a 10-hour task, both submitted at the start. */
    private val tasks =
        listOf(
            createTestTask(id = 0, duration = 10 * MINUTE, fragments = listOf(fragment(10 * MINUTE, CORE_SPEED))),
            createTestTask(id = 1, duration = 600 * MINUTE, fragments = listOf(fragment(600 * MINUTE, CORE_SPEED))),
        )

    private val filters = listOf(ComputeHostFilterSpec, VCpuFilterSpec(1.0), RamFilterSpec(1.0))

    @Test
    fun `a short task goes where it is clean now, a long task where it is clean over its run`() {
        val monitor =
            runTest(topology, tasks, allocationPolicy = RegionAllocationPolicySpec(filters, DurationCarbonScorerSpec()))

        assertAll(
            // A only runs the short task, for about 10 minutes; B runs the long task for about 10 hours
            { assertEquals(10, busyMinutes(monitor, A), 1) },
            { assertEquals(600, busyMinutes(monitor, B), 1) },
        )
    }

    @Test
    fun `greedy placement sends both tasks to where it is clean now`() {
        val monitor = runTest(topology, tasks, allocationPolicy = RegionAllocationPolicySpec(filters, GreedyCarbonScorerSpec))

        assertAll(
            { assertTrue(busyMinutes(monitor, A) >= 599) { "The long task did not run on $A" } },
            { assertEquals(0, busyMinutes(monitor, B)) { "A task ran on $B" } },
        )
    }

    /** The number of one-minute samples in which [host] did any work. */
    private fun busyMinutes(
        monitor: TestMetricExporter,
        host: String,
    ): Int = monitor.hostCpuSupplied.getValue(host).count { it > 0.0 }

    private fun assertEquals(
        expected: Int,
        actual: Int,
        tolerance: Int,
    ) = assertTrue(actual in expected - tolerance..expected + tolerance) { "Expected $expected ± $tolerance, but was $actual" }

    private fun dataCenter(
        name: String,
        carbon: InlineTraceBasedCarbonSpec,
    ): DataCenterSpec =
        DataCenterSpec(
            clusters =
                listOf(
                    ClusterSpec(
                        name = "C-$name",
                        hosts =
                            listOf(
                                HostSpec(
                                    name = name,
                                    cpu = CpuSpec(coreCount = 4, coreSpeed = Frequency.ofMHz(CORE_SPEED)),
                                    memory = MemorySpec(size = DataSize.ofGB(128)),
                                    cpuPowerModel = LinearPowerModelSpec(idlePower = Power.ofWatts(100), maxPower = Power.ofWatts(200)),
                                ),
                            ),
                    ),
                ),
            name = name,
            powerSource = PowerSourceSpec(carbon = carbon),
        )

    private fun trace(vararg intensities: Pair<Long, Double>): InlineTraceBasedCarbonSpec =
        InlineTraceBasedCarbonSpec(intensities.map { (time, intensity) -> CarbonIntensitySpec(Timestamp.ofEpochMs(time), intensity) })

    private companion object {
        const val CORE_SPEED = 2000.0
        const val A = "A"
        const val B = "B"
    }
}
