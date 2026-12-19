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

package org.opendc.simulator.compute.scheduler.scoring

import org.opendc.simulator.compute.task.SimTask
import java.util.SplittableRandom

/**
 * A carbon-blind [TaskScorer] that orders the sites at random for each task (P0-random): a site scores a number drawn
 * uniformly from [0, 1), derived from [seed], the task's id and the site's [CarbonSite.carbonKey]. The lowest score is
 * tried first. The draw depends on nothing else, so the same seed gives the same order for the same task, and so the
 * same placements; a site keeps its score for a task however often the task is tried.
 *
 * Reproducible when the sites are keyed by name, as regions are (their zone key).
 *
 * @param seed The seed of every draw.
 */
public class RandomOrderScorer(private val seed: Long = 0) : TaskScorer {
    override fun score(
        site: CarbonSite,
        task: SimTask,
    ): Double = scoreOf(task.id, site.carbonKey)

    /** The score of the site keyed [key] for the task with id [taskId]. */
    public fun scoreOf(
        taskId: Int,
        key: Any,
    ): Double = SplittableRandom(mixSeed(seed, taskId.toLong(), key.hashCode().toLong())).nextDouble()

    override fun toString(): String = "RandomOrderScorer(seed=$seed)"
}
