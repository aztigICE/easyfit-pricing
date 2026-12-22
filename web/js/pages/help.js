// How pricing works: the rules in plain English, a page guide and the backup guide.
import { h, clear } from "../dom.js";
import { pageHead } from "../ui.js";
import { MOD_NAME } from "../keys.js";

export async function mount(container) {
  clear(container);
  const rule = (n, title, ...body) => h("div", { class: "rule" }, h("span", { class: "rule-num" }, String(n)), h("div", { class: "stack" }, h("h3", null, title), ...body));
  const ex = (...lines) => h("div", { class: "example" }, ...lines.map((l) => h("span", null, `Example: ${l}`)));
  const kbd = (k) => h("kbd", null, k);

  container.append(
    pageHead("How pricing works", "You type five things. EasyFit Pricing works out every price from them."),
    h("div", { class: "help" },
      h("section", { class: "nb-card" }, h("div", { class: "nb-card-head" }, h("h2", null, "What you enter")),
        h("div", { class: "nb-card-body" }, h("ul", null,
          h("li", null, h("strong", null, "On Items: "), "item name, initial inventory, arrival date and arrival price (₱25, ₱50, ₱75 …)."),
          h("li", null, h("strong", null, "On Daily sales: "), "pieces sold for each item, once a day.")),
          h("p", null, "Everything else — stock left, % sold, suggested price, today's price and the next selling day's price — is calculated."))),

      h("section", null, h("h2", null, "The pricing rules"), h("div", { class: "nb-card rules" },
        rule(1, "Selling days are Monday to Saturday",
          h("p", null, "Holidays count as selling days. Sundays are always closed: nothing is sold, nothing arrives and prices don't move. Saturday's next selling day is Monday.")),
        rule(2, "A batch starts at its arrival price",
          h("p", null, "On the day it goes on sale, a batch sells at its arrival price.")),
        rule(3, "Suggested price",
          h("p", null, "Suggested price = arrival price × (1 − sold to date ÷ initial inventory). It always uses the arrival price, never today's price."),
          ex("₱375 arrival, 231 pieces, 139 sold → ₱375 × (1 − 139 ÷ 231) = ₱149.35")),
        rule(4, "Drop ₱25 when the suggested price is ₱25 or more below",
          h("p", null, "After each selling day, if the suggested price is at least ₱25 below today's price, tomorrow's price is ₱25 lower. The check is done with exact whole numbers, so an exact ₱25 gap always counts."),
          ex("₱100 arrival, 4 pieces, 1 sold → suggested ₱75, exactly ₱25 below ₱100 → tomorrow ₱75.")),
        rule(5, "Or drop ₱25 after 3 days at the same price",
          h("p", null, "If the gap rule didn't drop the price, and the item has sat at the same price for 3 selling days, the 4th day is ₱25 lower. Days you didn't enter count as 0 sold, so this rule keeps running."),
          ex("₱200 on Mon, Tue, Wed with slow sales → ₱175 on Thursday.")),
        rule(6, "One step a day, never below ₱25 — then ₱10",
          h("p", null, "Prices move at most one ₱25 step per selling day, however far behind the suggested price is. The ₱25 rules stop at ₱25. After 2 selling days at ₱25 the price drops to the ₱10 floor and stays there until the batch sells out."),
          ex("₱50 → ₱50 → ₱50 → ₱25 → ₱25 → ₱10 → ₱10 …")))),

      h("section", null, h("h2", null, "Restocks"),
        h("p", null, "Adding an arrival with an existing name (any capitals) adds a new batch. Each batch keeps its own arrival price, inventory, suggested price and markdowns."),
        h("ul", null,
          h("li", null, h("strong", null, "Old batch sold out: "), "the new batch goes on sale the selling day after the sell-out (or on its arrival date if later). This date is fixed."),
          h("li", null, h("strong", null, "Old batch still has stock: "), "the old stock sells first. The new batch is planned for the selling day after the old stock reaches ₱10 — shown as “From ~date”. While old stock remains, that date moves forward one selling day at a time; it's fixed the moment the old stock sells out."),
          h("li", null, h("strong", null, "Done with the old stock before it sells out: "), "choose Close arrival in the item's ⋯ menu on Items and pick its last day on sale. The leftover pieces stay on record as left over, never as sold, and the new batch goes on sale the next selling day (or on its arrival date if later). Reopen in the same menu undoes it until the new batch has sales.")),
        h("p", null, "If you correct sales so a sold-out batch has stock again, the newer batch goes back to waiting — but only if it hasn't sold anything yet. Otherwise use Correct sales on the newer batch first.")),

      h("section", null, h("h2", null, "Pages and columns"),
        h("dl", null,
          h("dt", null, "Daily sales"), h("dd", null, "Pick a date (today by default), type pieces sold, Save sales. Blank boxes save as 0. The red banner lists past days with no entry."),
          h("dt", null, "Open stock"), h("dd", null, "Pieces in stock when the shop opened that day."),
          h("dt", null, "Sold today / Sold to date"), h("dd", null, "Pieces sold ÷ inventory at open; sold to date ÷ initial inventory."),
          h("dt", null, "Suggested"), h("dd", null, "Rule 3 using sales up to and including that day."),
          h("dt", null, "Tomorrow"), h("dd", null, "The next selling day's price and why. A red price with the old one struck through means a markdown."),
          h("dt", null, "Items"), h("dd", null, "Add arrivals and restocks. The ⋯ menu on each row has Rename, Correct sales, Cost and bale, Close arrival, Delete newest batch and Delete item."),
          h("dt", null, "Pricing calendar"), h("dd", null, "Forecast shows each day's price until the last item reaches ₱10 if nothing more sells. History shows the last 30 selling days with pieces sold."),
          h("dt", null, "Performance"), h("dd", null, "One item's current batch: totals, a price staircase with the suggested price and the forecast to ₱10, and daily sales bars."),
          h("dt", null, "3-week history"), h("dd", null, "Totals and daily prices for 3 weeks ending on any date in the last 60 days."),
          h("dt", null, "Excel report"), h("dd", null, "Price list, past month, next month, inventory & sales and arrival history in one workbook, sorted like Items."),
          h("dt", null, "Inventory & sales"), h("dd", null, "Summary has one row per item: its latest arrival, what sold and what is left. A grey row has sold out or was closed, and nothing newer is on sale. Choose an item to see all its arrivals. Days counts every calendar day since it went on sale, Sundays included."),
          h("dt", null, "Hidden items"), h("dd", null, "An item whose latest batch sold out or was closed more than 60 days ago is hidden from the price pages. Inventory & sales and its Excel sheets still show it. Its data is kept, and adding an arrival with the same name brings it back."))),

      h("section", null, h("h2", null, "Backups"),
        h("ul", null,
          h("li", null, "A backup is saved automatically every day (the newest 60 are kept), and before anything is deleted (newest 20)."),
          h("li", null, h("strong", null, "Export Backup "), "(bottom of the sidebar) saves a copy of all your data as a .db file — keep one on a USB stick."),
          h("li", null, h("strong", null, "Restore Backup "), "replaces everything with a backup file. The file is checked first, and a safety copy of your current data is saved before the swap."),
          h("li", null, "If the app warns that the computer's date looks wrong, fix the computer's clock before saving sales."))),

      h("section", null, h("h2", null, "Keyboard"),
        h("ul", null,
          h("li", null, kbd(MOD_NAME), " + ", kbd("1"), " … ", kbd("8"), " switch pages."),
          h("li", null, kbd(MOD_NAME), " + ", kbd("S"), " saves Daily sales."),
          h("li", null, kbd("Enter"), " / ", kbd("↓"), " and ", kbd("↑"), " move between pieces-sold boxes.")))));
}
