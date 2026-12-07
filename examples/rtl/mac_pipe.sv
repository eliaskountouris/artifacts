// INT8 dot-product pipeline (RTL counterpart of examples/models/mac_pipe.py), used as the demo for
// `artifacts rtl`. IN (2-deep skid buffer) -> MUL (LANES signed 8x8 multiplies) -> ADD (adder tree)
// -> OUT (requantise + output register). Global stall: the whole pipe freezes while m_tready is low.
module mac_pipe #(
  parameter int LANES = 4,
  parameter int SHIFT = 6,
  localparam int ACC_W = 16 + $clog2(LANES)
) (
  input  logic                 clk,
  input  logic                 rst_n,
  // AXI-Stream in: LANES activations and LANES weights per beat
  input  logic                 s_tvalid,
  output logic                 s_tready,
  input  logic [LANES*8-1:0]   s_act,
  input  logic [LANES*8-1:0]   s_wgt,
  // AXI-Stream out: one requantised INT8 result per beat
  output logic                 m_tvalid,
  input  logic                 m_tready,
  output logic signed [7:0]    m_tdata,
  output logic [1:0]           state_o
);
  logic advance;
  assign advance = m_tready || !m_tvalid;

  // IN: skid buffer
  logic              in_valid;
  logic [LANES*8-1:0] in_act, in_wgt;
  skid_buffer #(.W(LANES*16)) u_in (
    .clk, .rst_n,
    .s_valid(s_tvalid), .s_ready(s_tready), .s_data({s_act, s_wgt}),
    .m_valid(in_valid), .m_ready(advance), .m_data({in_act, in_wgt})
  );

  // MUL: one DSP per lane
  logic signed [15:0] prod [LANES];
  logic               mul_valid;
  for (genvar i = 0; i < LANES; i++) begin : g_lane
    mul8 u_mul (
      .clk, .en(advance),
      .a(in_act[i*8 +: 8]), .b(in_wgt[i*8 +: 8]), .p(prod[i])
    );
  end
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) mul_valid <= 1'b0;
    else if (advance) mul_valid <= in_valid;

  // ADD: adder tree
  logic signed [ACC_W-1:0] acc;
  logic                    add_valid;
  adder_tree #(.N(LANES), .IN_W(16)) u_add (
    .clk, .en(advance), .in_valid(mul_valid), .x(prod), .sum(acc), .out_valid(add_valid)
  );

  // OUT: requantise (round half up, saturate) into the output register
  requant #(.IN_W(ACC_W), .SHIFT(SHIFT)) u_out (
    .clk, .rst_n, .en(advance), .in_valid(add_valid), .acc(acc),
    .out_valid(m_tvalid), .q(m_tdata)
  );

  // a tiny status FSM, to show state-machine extraction
  typedef enum logic [1:0] {IDLE, RUN, STALL} state_t;
  state_t state;
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) state <= IDLE;
    else case (state)
      IDLE:  if (s_tvalid) state <= RUN;
      RUN:   if (m_tvalid && !m_tready) state <= STALL;
             else if (!s_tvalid && !in_valid) state <= IDLE;
      STALL: if (m_tready) state <= RUN;
      default: state <= IDLE;
    endcase
  assign state_o = state;
endmodule

module skid_buffer #(parameter int W = 8) (
  input  logic         clk, rst_n,
  input  logic         s_valid, output logic s_ready, input  logic [W-1:0] s_data,
  output logic         m_valid, input  logic m_ready, output logic [W-1:0] m_data
);
  logic [W-1:0] mem [2];        // 2-entry buffer
  logic         wr, rd;
  logic [1:0]   count;
  assign s_ready = count < 2;
  assign m_valid = count != 0;
  assign m_data  = mem[rd];
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) begin count <= '0; wr <= 1'b0; rd <= 1'b0; end
    else begin
      if (s_valid && s_ready) begin mem[wr] <= s_data; wr <= !wr; end
      if (m_valid && m_ready) rd <= !rd;
      count <= count + (s_valid && s_ready) - (m_valid && m_ready);
    end
endmodule

module mul8 (
  input  logic clk, en,
  input  logic signed [7:0] a, b,
  output logic signed [15:0] p
);
  always_ff @(posedge clk) if (en) p <= a * b;
endmodule

module adder_tree #(parameter int N = 4, parameter int IN_W = 16) (
  input  logic clk, en, in_valid,
  input  logic signed [IN_W-1:0] x [N],
  output logic signed [IN_W+$clog2(N)-1:0] sum,
  output logic out_valid
);
  logic signed [IN_W+$clog2(N)-1:0] s;
  always_comb begin
    s = '0;
    for (int i = 0; i < N; i++) s += x[i];
  end
  always_ff @(posedge clk) if (en) begin sum <= s; out_valid <= in_valid; end
endmodule

module requant #(parameter int IN_W = 18, parameter int SHIFT = 6) (
  input  logic clk, rst_n, en, in_valid,
  input  logic signed [IN_W-1:0] acc,
  output logic out_valid,
  output logic signed [7:0] q
);
  logic signed [IN_W-1:0] r;
  assign r = (acc + (IN_W'(1) <<< (SHIFT - 1))) >>> SHIFT;
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) begin out_valid <= 1'b0; q <= '0; end
    else if (en) begin
      out_valid <= in_valid;
      q <= r > 127 ? 8'sd127 : r < -128 ? -8'sd128 : r[7:0];
    end
endmodule
