package com.shopai.android.viewmodel

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.shopai.android.data.api.PlanEvent
import com.shopai.android.data.api.PlanStreamClient
import com.shopai.android.data.api.RetrofitClient
import com.shopai.android.data.api.SupabaseAuth
import com.shopai.android.data.model.ChatItem
import com.shopai.android.data.model.ErrorKind
import com.shopai.android.data.model.OutfitPlanRequest
import com.shopai.android.data.model.OutfitPlanResponse
import com.shopai.android.data.model.PlanResponse
import com.shopai.android.data.model.PlanStep
import com.shopai.android.data.model.StepState
import com.shopai.android.data.model.StepStatus
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Job
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import java.util.UUID

/**
 * Owns the conversation with Sia. Held at activity scope so the screen that starts a
 * request and the screen that shows it are talking to the same transcript.
 */
class ChatViewModel(application: Application) : AndroidViewModel(application) {

    private val _items = MutableStateFlow<List<ChatItem>>(emptyList())
    val items: StateFlow<List<ChatItem>> = _items.asStateFlow()

    private val _selectedOptionIds = MutableStateFlow<Set<String>>(emptySet())
    val selectedOptionIds: StateFlow<Set<String>> = _selectedOptionIds.asStateFlow()

    private val _isPlanning = MutableStateFlow(false)
    val isPlanning: StateFlow<Boolean> = _isPlanning.asStateFlow()

    /** Results of the last successful plan. Deliberately kept out of the transcript. */
    private val _planIdeas = MutableStateFlow<List<OutfitPlanResponse>>(emptyList())
    val planIdeas: StateFlow<List<OutfitPlanResponse>> = _planIdeas.asStateFlow()

    /**
     * The run this conversation is on. Not UI state - nothing renders it - so a
     * plain var rather than a StateFlow. Set once per conversation in
     * [startNewConversation] and sent with every plan call after that, which is
     * what lets a vague request climb clarity tiers across turns instead of each
     * message starting a fresh run on the server.
     */
    private var currentRunId: String? = null

    /** The plan in flight - the POST, then the status polls after it. Cancelled by a stop. */
    private var planJob: Job? = null

    /** The thinking line that plan's progress is drawn on, so a stop can replace it. */
    private var planThinkingId: String? = null

    private val planStream = PlanStreamClient()

    /** The step checklist drawn under the thinking line while the server's design runs. */
    private var planBlockId: String? = null

    /** The collector reading the stream. Cancelling it closes the connection and nothing else. */
    private var streamCollect: Job? = null

    /** The id of the last event received, which is where a reconnect resumes from. */
    private var lastEventId: String? = null

    @Volatile private var closedByUser = false
    @Volatile private var resumeRequested = false
    private var resumeSignal: CompletableDeferred<Unit>? = null

    // ---------------------------------------------------------------- transcript

    /** Replaces the whole transcript. */
    fun setChat(items: List<ChatItem>) {
        _items.value = items
    }

    fun append(item: ChatItem) {
        _items.value = _items.value + item
    }

    fun appendAll(items: List<ChatItem>) {
        _items.value = _items.value + items
    }

    /** Swaps the item carrying the same id, leaving the rest untouched. */
    fun replace(item: ChatItem) {
        _items.value = _items.value.map { existing ->
            if (existing.id == item.id) item else existing
        }
    }

    /** Drops the item carrying [id], if any. */
    fun remove(id: String) {
        _items.value = _items.value.filterNot { it.id == id }
    }

    fun clear() {
        _items.value = emptyList()
        _selectedOptionIds.value = emptySet()
        _planIdeas.value = emptyList()
    }

    /**
     * Start a fresh conversation from a new request.
     *
     * A request arriving from the mood screen begins a new line of work, so the
     * previous transcript goes and a fresh run id is minted - every plan call
     * this conversation makes from here on carries it, which is what lets the
     * server treat a follow-up message as the same run rather than a new one.
     *
     * Clearing the *previous* run's task ledger is not this function's job -
     * that happens when the chat screen for that run is left, not when a new
     * one starts. See [clearCurrentTask].
     */
    fun startNewConversation(
        moodText: String,
        vibes: List<String> = emptyList(),
        occasional: Boolean = false
    ) {
        clear()
        currentRunId = newId()
        planOutfit(moodText = moodText, vibes = vibes, occasional = occasional)
    }

    /**
     * Drop the server's task ledger for the run this conversation is on.
     *
     * Called when the chat screen is left, not when a new conversation starts -
     * the ledger is scaffolding for one run, worthless once that run's screen is
     * gone. Best-effort: a failed cleanup must not block navigation, since the
     * user is already leaving.
     */
    fun clearCurrentTask() {
        // Nobody is left to read the polls. The server stops the run itself
        // when the ledger is cleared below.
        planJob?.cancel()
        val runId = currentRunId ?: return
        currentRunId = null
        viewModelScope.launch {
            try {
                RetrofitClient.apiService.clearTask(runId)
            } catch (e: Exception) {
                // Best-effort - see the doc comment above.
            }
        }
    }

    fun selectOption(optionId: String, multiSelect: Boolean = false) {
        _selectedOptionIds.value = when {
            !multiSelect -> setOf(optionId)
            optionId in _selectedOptionIds.value -> _selectedOptionIds.value - optionId
            else -> _selectedOptionIds.value + optionId
        }
    }

    // ----------------------------------------------------------------- thinking

    /** Shows a muted line naming the work in flight, and returns its id. */
    fun startThinking(text: String = "Thinking..."): String {
        val id = newId()
        append(ChatItem.Thinking(id = id, text = text))
        return id
    }

    /** Swaps the line's text as the work moves on. */
    fun updateThinking(id: String, text: String) {
        replace(ChatItem.Thinking(id = id, text = text))
    }

    /** Puts [output] exactly where the thinking line was, dropping the line itself. */
    fun finishThinking(id: String, output: ChatItem) {
        _items.value = _items.value.map { item -> if (item.id == id) output else item }
    }

    /** Convenience for the common case: the thinking line becomes a reply from Sia. */
    fun finishThinking(id: String, text: String) {
        finishThinking(id, ChatItem.AssistantMessage(id = newId(), text = text))
    }

    // ----------------------------------------------------------------- planning

    /**
     * Posts the composed prompt as the user's message and asks the backend for looks:
     * `outfit/plan/occasional` when [occasional], otherwise `outfit/plan/regular`.
     *
     * The call opens a Server-Sent Events stream: the server pushes `status`, `step`,
     * `question`, `plan`, `error` and `done` events as the run moves. Progress shows on
     * a single thinking line with a checklist of the server's steps under it, and the
     * reply takes the place of both. The run lives on the server and its heartbeat keeps
     * the connection honest; the app never polls - a lost connection is resumed.
     */
    fun planOutfit(
        moodText: String,
        vibes: List<String> = emptyList(),
        occasional: Boolean = false
    ) {
        val prompt = composePrompt(moodText, vibes)
        if (prompt.isBlank() || _isPlanning.value) return

        append(ChatItem.UserMessage(id = newId(), text = prompt))

        val thinkingId = startThinking("Curating your looks...")
        planThinkingId = thinkingId

        // Set before the launch, not inside it: a second tap in between would
        // otherwise slip past the guard above.
        _isPlanning.value = true
        _planIdeas.value = emptyList()

        planJob = viewModelScope.launch {
            try {
                val request = OutfitPlanRequest(
                    prompt = prompt,
                    userToken = SupabaseAuth.freshAccessToken(getApplication()),
                    runId = currentRunId
                )
                val path = if (occasional) "outfit/plan/occasional" else "outfit/plan/regular"

                streamPlan(thinkingId, path, request)
            } catch (e: CancellationException) {
                // A stop or a screen exit - whoever cancelled has already said so.
                throw e
            } catch (e: Exception) {
                failPlanning(
                    thinkingId,
                    e.message ?: "System is down and we'll be back shortly."
                )
            } finally {
                _isPlanning.value = false
                planThinkingId = null
                clearPlanBlock()
            }
        }
    }

    /**
     * Plans over the event stream and returns once the outcome has been shown.
     *
     * A dropped connection - including one the server's heartbeat stopped
     * confirming - is resumed from the last event id; a run the server no longer
     * knows (404) is over; after [MAX_STREAM_DROPS] drops in a row the plan fails.
     */
    private suspend fun streamPlan(
        thinkingId: String,
        path: String,
        request: OutfitPlanRequest
    ) {
        var runId: String? = currentRunId
        var finished = false
        var drops = 0
        lastEventId = null
        closedByUser = false
        resumeRequested = false

        while (!finished) {
            val flow = if (lastEventId == null) {
                planStream.start(path, request)
            } else {
                planStream.resume(runId ?: return failPlanning(thinkingId, STREAM_FAILED), lastEventId)
            }
            var failure: PlanEvent.Failure? = null

            coroutineScope {
                streamCollect = launch {
                    flow.collect { item ->
                        item.id?.let { lastEventId = it }
                        drops = 0

                        // The receive side: each kind of event updates what the user sees.
                        when (val event = item.event) {
                            is PlanEvent.Status -> {
                                if (event.runId.isNotBlank()) {
                                    runId = event.runId
                                    // A conversation that had no run yet is on the server's now.
                                    if (currentRunId == null) currentRunId = event.runId
                                }
                                if (event.message.isNotBlank()) updateThinking(thinkingId, event.message)
                            }

                            is PlanEvent.Steps -> showSteps(event.steps)
                            is PlanEvent.Question -> handlePlanResponse(thinkingId, event.response)
                            is PlanEvent.Plan -> handlePlanResponse(thinkingId, event.response)
                            is PlanEvent.Error -> handlePlanResponse(thinkingId, event.response)

                            is PlanEvent.Done -> {
                                finished = true
                                endWithoutResult(thinkingId, event.state)
                            }

                            is PlanEvent.Failure -> failure = event
                        }
                    }
                }
                streamCollect?.join()
            }

            if (finished) return

            if (closedByUser) {
                // The app closed the connection; the run goes on. Wait to be told to
                // reconnect, then pick up after the last event seen.
                if (!resumeRequested) {
                    val signal = CompletableDeferred<Unit>()
                    resumeSignal = signal
                    signal.await()
                }
                resumeRequested = false
                closedByUser = false
                continue
            }

            val lost = failure
            when {
                lost?.code == 404 -> {
                    failPlanning(thinkingId, "Sia lost track of this one. Try asking again.")
                    return
                }

                // Never got a single event, or the connection keeps dropping.
                lastEventId == null && runId == null || ++drops > MAX_STREAM_DROPS -> {
                    failPlanning(thinkingId, STREAM_FAILED)
                    return
                }

                else -> delay(STREAM_RETRY_MS * drops)
            }
        }
    }

    /**
     * The run ended. If nothing has replaced the thinking line yet - a cancel from
     * somewhere else, or a failure that sent no error event - say how it ended.
     */
    private fun endWithoutResult(thinkingId: String, state: String) {
        if (_items.value.none { it.id == thinkingId }) return
        when (state) {
            "cancelled" -> finishThinking(thinkingId, "Stopped. Tell me when you want to pick it back up.")
            else -> failPlanning(thinkingId, "Sia couldn't finish this one. Try again?")
        }
    }

    /** Shows the server's steps as a checklist under the thinking line. */
    private fun showSteps(steps: List<StepState>) {
        if (steps.isEmpty()) return
        val block = ChatItem.PlanBlock(
            id = planBlockId ?: newId().also { planBlockId = it },
            header = "Sia's plan",
            steps = steps.map { PlanStep(label = stepLabel(it.step), status = stepStatus(it.status)) }
        )
        if (_items.value.any { it.id == block.id }) replace(block) else append(block)
    }

    private fun clearPlanBlock() {
        planBlockId?.let { remove(it) }
        planBlockId = null
    }

    /** `find_shoes` reads as "Find shoes". */
    private fun stepLabel(step: String): String =
        step.replace('_', ' ').replace('-', ' ').trim().replaceFirstChar { it.uppercase() }

    private fun stepStatus(status: String): StepStatus = when (status) {
        "completed" -> StepStatus.DONE
        "in_progress" -> StepStatus.IN_PROGRESS
        "failed" -> StepStatus.FAILED
        "skipped" -> StepStatus.SKIPPED
        else -> StepStatus.TODO
    }

    /**
     * Closes the stream without stopping the run. The server keeps working; the
     * thinking line stays, and [resumeStream] reconnects and catches up on what was
     * missed. Meant for when the screen is not visible.
     */
    fun closeStream() {
        if (planJob?.isActive != true) return
        closedByUser = true
        streamCollect?.cancel()
    }

    /** Reconnects a stream closed by [closeStream], from the last event seen. */
    fun resumeStream() {
        resumeRequested = true
        resumeSignal?.complete(Unit)
    }

    /**
     * The user's stop. The stream ends here and now; the server is asked to stop the
     * crew too, best-effort - it ends at its next step, and nobody needs to wait
     * for that to say so.
     */
    fun stopPlanning() {
        val job = planJob ?: return
        if (!job.isActive) return
        job.cancel()

        planThinkingId?.let { finishThinking(it, "Stopped. Tell me when you want to pick it back up.") }
        planThinkingId = null
        clearPlanBlock()
        _isPlanning.value = false

        currentRunId?.let { runId -> viewModelScope.launch { stopOnServer(runId) } }
    }

    private suspend fun stopOnServer(runId: String) {
        try {
            RetrofitClient.apiService.stopPlan(runId)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // Best-effort - see stopPlanning.
        }
    }

    /** Turns one envelope into whatever the transcript should show for it. */
    private fun handlePlanResponse(thinkingId: String, body: PlanResponse) {
        when (body.kind) {
            KIND_PLAN -> {
                _planIdeas.value = body.outfits
                finishThinking(
                    thinkingId,
                    body.message.ifBlank { ideasReadyText(body.outfits.size) }
                )
            }

            KIND_MESSAGE -> finishThinking(thinkingId, body.message)

            KIND_PERMISSION -> {
                remove(thinkingId)
                append(ChatItem.Permission(id = newId(), text = body.message))
            }

            KIND_ERROR -> failPlanning(thinkingId, body.message, errorKind(body.errorKind))

            // Only a poll loop should see this, but a stray one still means "working on it".
            KIND_STATUS -> updateThinking(thinkingId, body.message.ifBlank { "Still working..." })

            // An unknown kind is a newer server talking to an older app: say the
            // message rather than dropping the turn on the floor.
            else -> finishThinking(
                thinkingId,
                body.message.ifBlank { "Sia sent something this version can't show yet." }
            )
        }
    }

    private fun errorKind(raw: String): ErrorKind = when (raw) {
        "out_of_scope" -> ErrorKind.OUT_OF_SCOPE
        "not_allowed" -> ErrorKind.NOT_ALLOWED
        "clarification" -> ErrorKind.CLARIFICATION
        else -> ErrorKind.SYSTEM_DOWN
    }

    /** Drops the thinking line - the work stopped, it did not finish - and says why. */
    private fun failPlanning(
        thinkingId: String,
        message: String,
        kind: ErrorKind = ErrorKind.SYSTEM_DOWN
    ) {
        remove(thinkingId)
        append(
            ChatItem.Error(
                id = newId(),
                text = message.ifBlank { "Something went wrong on Sia's side." },
                kind = kind
            )
        )
    }

    private fun ideasReadyText(count: Int): String = when (count) {
        0 -> "I couldn't pull a look together for that. Tell me a bit more?"
        1 -> "I've curated a look for you."
        else -> "I've curated $count looks for you."
    }

    private fun composePrompt(moodText: String, vibes: List<String>): String {
        val vibesText = vibes.joinToString(", ")
        return when {
            moodText.isNotBlank() && vibesText.isNotBlank() -> "$moodText. Vibe: $vibesText"
            moodText.isNotBlank() -> moodText
            else -> vibesText
        }
    }

    private fun newId(): String = UUID.randomUUID().toString()

    private companion object {
        const val KIND_PLAN = "plan"
        const val KIND_MESSAGE = "message"
        const val KIND_PERMISSION = "permission"
        const val KIND_ERROR = "error"
        const val KIND_STATUS = "status"
        const val STREAM_FAILED = "Lost touch with Sia. Try again?"

        const val STREAM_RETRY_MS = 1_000L
        const val MAX_STREAM_DROPS = 3
    }
}
